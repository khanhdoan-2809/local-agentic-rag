variable "region" {
  type    = string
  default = "ap-southeast-1"
}

variable "my_ip" {
  type        = string
  description = "Your public IP with /32, e.g. 1.2.3.4/32"
}

variable "instance_type" {
  type = string
  # Cheapest x86 with enough RAM: 2 vCPU, 4 GB, ~$34/month in Singapore (t3.large: 8 GB, ~$77).
  # The API needs ~3 GB for its models, so ec2.tf adds a 4 GB swap file.
  # Too slow or out of memory? Set instance_type = "t3a.large" (8 GB, ~$69).
  # t4g (ARM) is cheaper still, but the images are built for x86 only.
  default = "t3a.medium"
}

variable "github_repo" {
  type    = string
  default = "khanhdoan-2809/local-agentic-rag"
}

variable "bedrock_model_id" {
  type        = string
  default     = "apac.amazon.nova-micro-v1:0" # APAC cross-region profile: no on-demand Nova in ap-southeast-1
  description = "The only Bedrock model the server may call. Keep it the same as BEDROCK_MODEL_ID in the server .env"
}