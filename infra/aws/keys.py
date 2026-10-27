"""Secrets owned by "Cloudflare and keys" (runbook: infra/aws/tunnel.md). Pulumi creates only the empty containers;
values are put in from the Mac with infra/aws/put-secret.sh and never pass through Pulumi or its state. Boxes read
them at boot with infra/aws/fetch-secrets.sh into a root-only .env (secret name earthgrep/<scope>/<NAME> -> NAME=)."""

import pulumi
import pulumi_aws as aws

SHARED = {
    "ANTHROPIC_API_KEY": "Anthropic Console key, workspace earthgrep (expires 18 Nov 2026)",
    "ANTHROPIC_API_KEY_FALLBACK": "Second Anthropic Console key with its own spending limit; the agent switches to it",
    "CLOUDFLARE_TUNNEL_TOKEN": "Connector token of Cloudflare tunnel earthgrep-app (app.* and dev.earthgrep.com)",
}

shared = {
    name: aws.secretsmanager.Secret(
        f"shared-{name}",
        name=f"earthgrep/shared/{name}",
        description=desc,
        recovery_window_in_days=7,
        # holds a value Pulumi never sees: a replace or delete would lose it, so both need an explicit unprotect
        opts=pulumi.ResourceOptions(protect=True),
    )
    for name, desc in SHARED.items()
}

pulumi.export("shared_secret_arns", {name: s.arn for name, s in shared.items()})
