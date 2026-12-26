output "instance_id" { value = aws_instance.server.id }
output "public_ip" { value = aws_eip.chat.public_ip }
output "deploy_role_arn" { value = aws_iam_role.deploy.arn }

output "admin_instance_id" { value = aws_instance.admin.id }
output "admin_public_ip" { value = aws_eip.admin.public_ip }
output "db_address" { value = aws_db_instance.accounts.address }
output "db_master_secret_arn" { value = aws_db_instance.accounts.master_user_secret[0].secret_arn }
