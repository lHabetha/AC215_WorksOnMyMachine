"""VPC with one public subnet: every box has a public IPv4 for outgoing traffic (no NAT), and no security group admits
anything from the internet. Shell access is SSM Session Manager only. S3 traffic uses the gateway endpoint (free).
"""

import pulumi_aws as aws

from common import AZ, REGION, SUBNET_CIDR, VPC_CIDR, tags

vpc = aws.ec2.Vpc(
    "vpc", cidr_block=VPC_CIDR, enable_dns_hostnames=True, enable_dns_support=True, tags=tags("earthgrep")
)
igw = aws.ec2.InternetGateway("igw", vpc_id=vpc.id, tags=tags("earthgrep"))
routes = aws.ec2.RouteTable(
    "public-rt",
    vpc_id=vpc.id,
    routes=[aws.ec2.RouteTableRouteArgs(cidr_block="0.0.0.0/0", gateway_id=igw.id)],
    tags=tags("earthgrep-public"),
)
subnet = aws.ec2.Subnet(
    "public",
    vpc_id=vpc.id,
    availability_zone=AZ,
    cidr_block=SUBNET_CIDR,
    map_public_ip_on_launch=True,
    tags=tags("earthgrep-public"),
)
aws.ec2.RouteTableAssociation("public", subnet_id=subnet.id, route_table_id=routes.id)
aws.ec2.VpcEndpoint(
    "s3-endpoint",
    vpc_id=vpc.id,
    service_name=f"com.amazonaws.{REGION}.s3",
    vpc_endpoint_type="Gateway",
    route_table_ids=[routes.id],
    tags=tags("earthgrep-s3"),
)

_egress = [aws.ec2.SecurityGroupEgressArgs(protocol="-1", from_port=0, to_port=0, cidr_blocks=["0.0.0.0/0"])]


def _group(name: str, description: str) -> aws.ec2.SecurityGroup:
    # Ingress rules are separate resources so groups can reference each other.
    return aws.ec2.SecurityGroup(
        name, name=name, description=description, vpc_id=vpc.id, egress=_egress, tags=tags(name)
    )


sg_app = _group("eg-app", "App VMs: no inbound (the Cloudflare tunnel is outbound)")
sg_search = _group("eg-search", "Search box: gate 9200 from the App VMs")
sg_data = _group("eg-data", "Data box: Postgres 5432 and Redis 6379 from the App VMs")


def _allow(
    name: str, group: aws.ec2.SecurityGroup, port: int, source: aws.ec2.SecurityGroup, protocol: str = "tcp"
) -> None:
    aws.vpc.SecurityGroupIngressRule(
        name,
        security_group_id=group.id,
        referenced_security_group_id=source.id,
        ip_protocol=protocol,
        from_port=port,
        to_port=port,
        tags=tags(name),
    )


_allow("search-9200-from-app", sg_search, 9200, sg_app)
_allow("data-5432-from-app", sg_data, 5432, sg_app)
_allow("data-6379-from-app", sg_data, 6379, sg_app)

# k3s cluster over the two App VMs (infra/k8s/README.md): eg-app-1 is the server, eg-app-2 joins it. Only App VM to
# App VM: the API server and supervisor (6443), the kubelet (10250, also scraped by metrics-server for the HPA) and
# flannel's VXLAN pod network (8472/udp). Nothing from outside the group.
_allow("app-6443-from-app", sg_app, 6443, sg_app)
_allow("app-10250-from-app", sg_app, 10250, sg_app)
_allow("app-8472-from-app", sg_app, 8472, sg_app, protocol="udp")
