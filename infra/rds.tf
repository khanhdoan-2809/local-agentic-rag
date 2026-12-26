# Every subnet of the VPC the servers run in (RDS wants at least two zones)
data "aws_subnets" "servers" {
  filter {
    name   = "vpc-id"
    values = [aws_security_group.server.vpc_id]
  }
}

resource "aws_db_subnet_group" "accounts" {
  name       = "rag-accounts"
  subnet_ids = data.aws_subnets.servers.ids
}

resource "aws_security_group" "accounts" {
  name        = "rag-accounts-db"
  description = "PostgreSQL from the chat and admin servers only"
  vpc_id      = aws_security_group.server.vpc_id

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.server.id, aws_security_group.admin.id]
  }
}

resource "aws_db_instance" "accounts" {
  identifier = "rag-accounts"

  engine                     = "postgres"
  engine_version             = "17"
  auto_minor_version_upgrade = true
  instance_class             = var.db_instance_class

  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true

  db_name                     = "rag"
  username                    = "rag_master"
  manage_master_user_password = true

  db_subnet_group_name   = aws_db_subnet_group.accounts.name
  vpc_security_group_ids = [aws_security_group.accounts.id]
  publicly_accessible    = false

  backup_retention_period = 7
  backup_window           = "19:00-19:30"
  maintenance_window      = "sun:20:00-sun:20:30"
  copy_tags_to_snapshot   = true

  deletion_protection       = true
  skip_final_snapshot       = false
  final_snapshot_identifier = "rag-accounts-final"

  tags = { Name = "rag-accounts" }

  lifecycle {
    prevent_destroy = true
  }
}
