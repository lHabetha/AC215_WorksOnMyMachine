"""Team admins (owner: monitoring thread): full AdministratorAccess logins for teammates Linus trusts with everything.

Same mechanism as Anthony's login (research.py): an Identity Center user (us-east-1) plus an Account Access
entitlement that maps the user to an IAM role. Identity Center has permission sets turned off, so there is no
permission set here. Each admin gets an own role, eg-admin-<name>, so CloudTrail shows who did what and removing one
person's access touches nothing else (delete the entry below and apply).

Nic Bohm (nicbohm@g.harvard.edu): full admin, approved by Linus on 1 Nov 2026, to build the monitoring dashboard.
Sign-in as in research/README.md §1-2, with role eg-admin-nic.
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
