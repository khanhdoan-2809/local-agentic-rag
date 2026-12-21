terraform {
  required_version = ">= 1.11"

  backend "s3" {
    bucket       = "khanhdoan-2809-rag-tfstate"
    key          = "local-agentic-rag/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }

  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

provider "aws" {
  region = var.region
}