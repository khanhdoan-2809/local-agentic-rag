resource "aws_security_group" "admin" {
  name        = "rag-admin-server"
  description = "Admin portal, allowed IP addresses only"
  vpc_id      = aws_security_group.server.vpc_id

  dynamic "ingress" {
    for_each = [80, 443]
    content {
      from_port   = ingress.value
      to_port     = ingress.value
      protocol    = "tcp"
      cidr_blocks = distinct(concat([var.my_ip], var.admin_allowed_ips))
    }
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_iam_role" "admin" {
  name = "rag-admin-server"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "admin_ssm" {
  role       = aws_iam_role.admin.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

# Let's Encrypt can't reach this server, so it proves with one DNS record that
# the host name is ours. It may write only that record, not where names point to.
resource "aws_iam_role_policy" "admin_certificate" {
  count = var.route53_zone_id == "" ? 0 : 1

  name = "certificate"
  role = aws_iam_role.admin.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "route53:ChangeResourceRecordSets"
        Resource = "arn:aws:route53:::hostedzone/${var.route53_zone_id}"
        Condition = {
          "ForAllValues:StringEquals" = {
            "route53:ChangeResourceRecordSetsNormalizedRecordNames" = ["_acme-challenge.${var.admin_host}"]
            "route53:ChangeResourceRecordSetsRecordTypes"           = ["TXT"]
          }
        }
      },
      {
        Effect   = "Allow"
        Action   = "route53:ListResourceRecordSets"
        Resource = "arn:aws:route53:::hostedzone/${var.route53_zone_id}"
      },
      {
        Effect   = "Allow"
        Action   = "route53:GetChange"
        Resource = "arn:aws:route53:::change/*"
      },
    ]
  })

  lifecycle {
    precondition {
      condition     = var.admin_host != ""
      error_message = "Set admin_host too: the rule allows only the record of that name."
    }
  }
}

resource "aws_iam_instance_profile" "admin" {
  name = "rag-admin-server"
  role = aws_iam_role.admin.name
}

resource "aws_instance" "admin" {
  ami                    = data.aws_ssm_parameter.ami.value
  instance_type          = var.admin_instance_type
  iam_instance_profile   = aws_iam_instance_profile.admin.name
  vpc_security_group_ids = [aws_security_group.admin.id]

  root_block_device {
    volume_size = 10
    encrypted   = true
  }

  credit_specification {
    cpu_credits = "standard"
  }

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  user_data = <<-EOT
    #!/bin/bash
    dd if=/dev/zero of=/swapfile bs=1M count=1024
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    echo '/swapfile none swap sw 0 0' >> /etc/fstab

    dnf install -y docker
    systemctl enable --now docker

    mkdir -p /usr/local/lib/docker/cli-plugins
    curl -fsSL https://github.com/docker/compose/releases/download/v5.8.1/docker-compose-linux-x86_64 \
      -o /usr/local/lib/docker/cli-plugins/docker-compose
    chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

    mkdir -p /opt/rag
  EOT

  tags = { Name = "local-agentic-rag-admin" }

  lifecycle {
    ignore_changes = [ami, user_data]
  }
}

resource "aws_eip" "admin" {
  domain   = "vpc"
  instance = aws_instance.admin.id
  tags     = { Name = "local-agentic-rag-admin" }
}

resource "aws_eip" "chat" {
  domain   = "vpc"
  instance = aws_instance.server.id
  tags     = { Name = "local-agentic-rag" }
}