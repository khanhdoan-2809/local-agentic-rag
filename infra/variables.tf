variable "region" {
  type    = string
  default = "us-east-1"
}

variable "my_ip" {
  type        = string
  description = "Your public IP with /32, e.g. 1.2.3.4/32"
}

variable "instance_type" {
  type    = string
  default = "t3.large"
}

variable "github_repo" {
  type    = string
  default = "khanhdoan-2809/local-agentic-rag"
}