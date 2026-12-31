# Runs `terraform plan` against a fake AWS: no login, no state, nothing created.

mock_provider "aws" {}

variables {
  my_ip             = "203.0.113.10/32"
  admin_allowed_ips = ["203.0.113.20/32"]
}

run "defaults" {
  command = plan

  assert {
    condition = (
      aws_db_instance.accounts.publicly_accessible == false &&
      aws_db_instance.accounts.storage_encrypted &&
      aws_db_instance.accounts.deletion_protection &&
      aws_db_instance.accounts.backup_retention_period == 7
    )
    error_message = "The database must be private, encrypted, backed up and protected from deletion."
  }

  assert {
    condition     = alltrue([for rule in aws_security_group.accounts.ingress : length(rule.cidr_blocks == null ? [] : rule.cidr_blocks) == 0])
    error_message = "The database accepts connections from security groups, never from IP addresses."
  }

  assert {
    condition = alltrue([
      for rule in aws_security_group.admin.ingress :
      rule.cidr_blocks == tolist(["203.0.113.10/32", "203.0.113.20/32"])
    ])
    error_message = "Only my_ip and admin_allowed_ips may reach the admin server."
  }

  assert {
    condition     = toset([for rule in aws_security_group.server.ingress : rule.from_port]) == toset([80, 443])
    error_message = "The chat server opens only 80 and 443."
  }

  # GitHub's own format for this repo, IDs included. To read it:
  # gh api repos/{owner}/{repo}/actions/oidc/customization/sub
  assert {
    condition = jsondecode(aws_iam_role.deploy.assume_role_policy).Statement[0].Condition == {
      StringEquals = { "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com" }
      StringLike = {
        "token.actions.githubusercontent.com:sub" = "repo:khanhdoan-2809@160370780/local-agentic-rag@1479638414:ref:refs/tags/v*"
      }
    }
    error_message = "Only version tags of this repo may use the deploy role, and the subject must match what GitHub sends."
  }
}

run "without_a_domain_the_admin_server_may_not_touch_dns" {
  command = plan

  assert {
    condition     = length(aws_iam_role_policy.admin_certificate) == 0
    error_message = "No DNS rights before there is a domain."
  }
}

run "the_admin_server_writes_one_dns_record" {
  command = plan

  variables {
    admin_host      = "admin.example.com"
    route53_zone_id = "Z123"
  }

  assert {
    condition = [
      for statement in jsondecode(aws_iam_role_policy.admin_certificate[0].policy).Statement :
      statement if statement.Action == "route53:ChangeResourceRecordSets"
      ] == [{
        Effect   = "Allow"
        Action   = "route53:ChangeResourceRecordSets"
        Resource = "arn:aws:route53:::hostedzone/Z123"
        Condition = {
          "ForAllValues:StringEquals" = {
            "route53:ChangeResourceRecordSetsNormalizedRecordNames" = ["_acme-challenge.admin.example.com"]
            "route53:ChangeResourceRecordSetsRecordTypes"           = ["TXT"]
          }
        }
    }]
    error_message = "Only the record for the certificate, or the admin server could move the whole domain."
  }

  assert {
    condition = alltrue([
      for statement in jsondecode(aws_iam_role_policy.admin_certificate[0].policy).Statement :
      statement.Resource != "*" && !strcontains(statement.Action, "*")
    ])
    error_message = "Every DNS right names its action and its zone."
  }
}

run "dns_rights_need_the_host_name" {
  command = plan

  variables {
    route53_zone_id = "Z123"
  }

  expect_failures = [aws_iam_role_policy.admin_certificate]
}

run "admin_portal_cannot_be_public" {
  command = plan

  variables {
    admin_allowed_ips = ["0.0.0.0/0"]
  }

  expect_failures = [var.admin_allowed_ips]
}
