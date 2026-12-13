data "aws_ssm_parameter" "ami" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_instance" "server" {
  ami                    = data.aws_ssm_parameter.ami.value
  instance_type          = var.instance_type
  iam_instance_profile   = aws_iam_instance_profile.server.name
  vpc_security_group_ids = [aws_security_group.server.id]

  root_block_device {
    volume_size = 30
  }

  credit_specification {
    cpu_credits = "standard"
  }

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2 # lets Docker containers use the server's role
  }

  user_data = <<-EOF
      #!/bin/bash

      # 4 GB swap: the models need ~3 GB and t3a.medium has 4 GB RAM.
      # Low swappiness keeps the models in RAM and swaps idle memory first.
      dd if=/dev/zero of=/swapfile bs=1M count=4096
      chmod 600 /swapfile
      mkswap /swapfile
      swapon /swapfile
      echo '/swapfile none swap sw 0 0' >> /etc/fstab
      echo 'vm.swappiness=10' > /etc/sysctl.d/99-swappiness.conf
      sysctl -p /etc/sysctl.d/99-swappiness.conf

      # Install Docker
      dnf install -y docker

      # Enable and start Docker automatically
      systemctl enable --now docker

      # Create Docker Compose plugin directory
      mkdir -p /usr/local/lib/docker/cli-plugins

      curl -fsSL https://github.com/docker/compose/releases/download/v5.8.1/docker-compose-linux-x86_64 \
        -o /usr/local/lib/docker/cli-plugins/docker-compose

      # Make Docker Compose executable
      chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

      # Create application directory for RAG
      mkdir -p /opt/rag
  EOF

  tags = { Name = "local-agentic-rag" }

  lifecycle {
    ignore_changes = [ami, user_data]
  }
}