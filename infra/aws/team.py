"""Team admins (owner: monitoring thread): full AdministratorAccess logins for teammates Linus trusts with everything.

Same mechanism as Anthony's login (research.py): an Identity Center user (us-east-1) plus an Account Access
entitlement that maps the user to an IAM role. Identity Center has permission sets turned off, so there is no
permission set here. Each admin gets an own role, eg-admin-<name>, so CloudTrail shows who did what and removing one
person's access touches nothing else (delete the entry below and apply).

Nic Bohm (nicbohm@g.harvard.edu): full admin, approved by Linus on 1 Nov 2026, to build the monitoring dashboard.
Sign-in as in research/README.md §1-2, with role eg-admin-nic.

Guard (Linus, 28 Nov 2026: Nic builds the Massachusetts agent with him; "never delete from S3"): every admin role also
gets eg-admin-<name>-guard, an explicit Deny that wins over AdministratorAccess. It blocks deleting S3 objects or
buckets in the earthgrep-* buckets, lifecycle rules that would expire them, terminating the Pulumi-managed boxes, and
changing the guard itself. It is a seat belt against mistakes, not a wall: an admin could still remove it on purpose.
Pulumi's own lock files (.pulumi/locks/) stay deletable, or `pulumi up` would hang on its lock.
"""

import json

import pulumi_aws as aws

from common import tags

SSO_REGION = "us-east-1"  # where the Identity Center instance lives

# name -> (given name, family name, Google sign-in email)
ADMINS = {
    "nic": ("Nic", "Bohm", "nicbohm@g.harvard.edu"),
}

sso = aws.ssoadmin.get_instances(region=SSO_REGION)
SSO_ARN, IDENTITY_STORE = sso.arns[0], sso.identity_store_ids[0]
access_app = aws.accountaccess.get_application(identity_center_instance_arn=SSO_ARN, region=SSO_REGION)

# Buckets whose data no person deletes (Linus's rule: never delete from S3).
_GUARD_BUCKETS = ["earthgrep-data-*", "earthgrep-ops-*", "earthgrep-audit-*", "earthgrep-pulumi-*"]


def guard_policy(role_name: str) -> str:
    """Explicit Deny statements for an admin role (see the module docstring)."""
    objects = [f"arn:aws:s3:::{b}/*" for b in _GUARD_BUCKETS if not b.startswith("earthgrep-pulumi")]
    # Pulumi state: stack files and history, but not .pulumi/locks/ (Pulumi deletes its lock after every run).
    objects += [f"arn:aws:s3:::earthgrep-pulumi-*/.pulumi/{p}" for p in ("stacks/*", "history/*", "backups/*")]
    buckets = [f"arn:aws:s3:::{b}" for b in _GUARD_BUCKETS]
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "NoS3ObjectDeletes",
                    "Effect": "Deny",
                    "Action": ["s3:DeleteObject", "s3:DeleteObjectVersion"],
                    "Resource": objects,
                },
                {"Sid": "NoS3BucketDeletes", "Effect": "Deny", "Action": "s3:DeleteBucket", "Resource": buckets},
                {
                    "Sid": "NoS3Expiry",
                    "Effect": "Deny",
                    # The audit bucket's 90-day rule belongs to the monitoring stack, which Nic runs: only the data,
                    # ops and Pulumi buckets are locked against lifecycle rules that would expire objects.
                    "Action": "s3:PutLifecycleConfiguration",
                    "Resource": [b for b in buckets if "audit" not in b],
                },
                {
                    "Sid": "NoTerminatingCoreBoxes",
                    "Effect": "Deny",
                    "Action": "ec2:TerminateInstances",
                    "Resource": "arn:aws:ec2:*:*:instance/*",
                    "Condition": {"StringEquals": {"aws:ResourceTag/ManagedBy": "pulumi"}},
                },
                {
                    "Sid": "GuardStays",
                    "Effect": "Deny",
                    "Action": ["iam:DeleteRolePolicy", "iam:PutRolePolicy", "iam:DeleteRole"],
                    "Resource": f"arn:aws:iam::*:role/{role_name}",
                },
            ],
        }
    )


# sts:TagSession is required, or credential retrieval for the entitlement fails (pulumi-aws accountaccess docs).
_TRUST = json.dumps(
    {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "account-access.amazonaws.com"},
                "Action": ["sts:AssumeRole", "sts:SetContext", "sts:TagSession"],
            }
        ],
    }
)

for key, (given, family, email) in ADMINS.items():
    role_name = f"eg-admin-{key}"
    role = aws.iam.Role(
        role_name,
        name=role_name,
        description=f"{given} {family}'s login (Account Access entitlement): AdministratorAccess",
        max_session_duration=12 * 3600,
        assume_role_policy=_TRUST,
        tags=tags(role_name),
    )
    aws.iam.RolePolicyAttachment(
        f"{role_name}-admin", role=role.name, policy_arn="arn:aws:iam::aws:policy/AdministratorAccess"
    )
    aws.iam.RolePolicy(f"{role_name}-guard", name=f"{role_name}-guard", role=role.name, policy=guard_policy(role_name))
    user = aws.identitystore.User(
        key,
        identity_store_id=IDENTITY_STORE,
        user_name=email,
        display_name=f"{given} {family}",
        name=aws.identitystore.UserNameArgs(given_name=given, family_name=family),
        emails=aws.identitystore.UserEmailsArgs(value=email, primary=True),
        region=SSO_REGION,
    )
    aws.accountaccess.Entitlement(
        f"{key}-admin",
        application_arn=access_app.arn,
        region=SSO_REGION,
        entitlement=aws.accountaccess.EntitlementEntitlementArgs(
            principal_role=aws.accountaccess.EntitlementEntitlementPrincipalRoleArgs(
                principal=aws.accountaccess.EntitlementEntitlementPrincipalRolePrincipalArgs(
                    identity_center=aws.accountaccess.EntitlementEntitlementPrincipalRolePrincipalIdentityCenterArgs(
                        user_id=user.user_id
                    )
                ),
                role_arn=role.arn,
            )
        ),
    )
