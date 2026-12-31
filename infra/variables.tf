variable "region" {
  type    = string
  default = "ap-southeast-1"
}

variable "my_ip" {
  type        = string
  description = "Your public IP with /32, e.g. 1.2.3.4/32"
}

variable "instance_type" {
  type    = string
  default = "t3a.medium"
}

variable "github_repo" {
  type        = string
  default     = "khanhdoan-2809@160370780/local-agentic-rag@1479638414"
  description = "The repo that may deploy, as GitHub names it in the OIDC login: owner@id/repo@id"
}

variable "bedrock_model_id" {
  type        = string
  default     = "apac.amazon.nova-micro-v1:0"
  description = "The only Bedrock model the server may call. Keep it the same as BEDROCK_MODEL_ID in the server .env"
}

variable "admin_allowed_ips" {
  type        = list(string)
  default     = []
  description = "IP addresses that may open the admin portal, besides my_ip, e.g. [\"1.2.3.4/32\"]"

  validation {
    condition     = !contains(var.admin_allowed_ips, "0.0.0.0/0")
    error_message = "The admin portal must not be open to the whole internet."
  }
}

variable "admin_instance_type" {
  type        = string
  default     = "t3a.micro"
  description = "Loads no models, so it needs little memory. x86 only, like the images"
}

variable "admin_host" {
  type        = string
  default     = ""
  description = "Host name of the admin portal, e.g. admin.example.com. The same as ADMIN_HOST in the admin server's .env"
}

variable "route53_zone_id" {
  type        = string
  default     = ""
  description = "The Route 53 hosted zone of that domain. Without it the admin server gets no certificate"
}

variable "db_instance_class" {
  type        = string
  default     = "db.t4g.micro"
  description = "The smallest RDS size: 2 vCPU, 1 GB. Enough for accounts and an audit log"
}
