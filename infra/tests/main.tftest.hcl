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
}

run "admin_portal_cannot_be_public" {
  command = plan

  variables {
    admin_allowed_ips = ["0.0.0.0/0"]
  }

  expect_failures = [var.admin_allowed_ips]
}
