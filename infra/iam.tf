resource "aws_iam_role" "server" {
  name = "rag-server"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "bedrock" {
  role = aws_iam_role.server.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["bedrock:InvokeModel"]
      # The profile, plus the model in every region it may send the call to
      Resource = [
        "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.current.account_id}:inference-profile/${var.bedrock_model_id}",
        "arn:aws:bedrock:*::foundation-model/${local.bedrock_base_model}",
      ]
    }]
  })
}

data "aws_caller_identity" "current" {}

locals {
  # "apac.amazon.nova-micro-v1:0" -> "amazon.nova-micro-v1:0"
  bedrock_base_model = replace(var.bedrock_model_id, "/^(apac|us|eu|jp|au|global)\\./", "")
}

resource "aws_iam_instance_profile" "server" {
  role = aws_iam_role.server.name
}