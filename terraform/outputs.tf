output "alb_dns_name" {
  description = "Public DNS name of the ALB."
  value       = aws_lb.this.dns_name
}

output "ws_endpoint_url" {
  description = "Backend WebSocket endpoint. HTTP/ws only for now (no domain/ACM cert yet) - use with a frontend served from localhost; see README follow-ups for adding wss://."
  value       = "ws://${aws_lb.this.dns_name}/ws"
}

output "ecr_repository_url" {
  description = "ECR repository URL to build/tag/push the backend image to."
  value       = aws_ecr_repository.backend.repository_url
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.this.name
}

output "ecs_service_name" {
  value = aws_ecs_service.backend.name
}
