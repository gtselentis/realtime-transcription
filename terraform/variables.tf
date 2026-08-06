variable "aws_region" {
  description = "AWS region to deploy into. Must be a region where Amazon Transcribe streaming is available."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Short name used to prefix/tag all resources."
  type        = string
  default     = "realtime-transcription"
}

variable "environment" {
  description = "Environment name (e.g. dev, staging, prod) - used in tags and naming."
  type        = string
  default     = "dev"
}

variable "vpc_cidr" {
  description = "CIDR block for the new VPC."
  type        = string
  default     = "10.0.0.0/16"
}

variable "container_image" {
  description = "Full ECR image URI (including tag) to deploy. Leave empty to have the task definition reference the repo with the :latest tag - set explicitly once you have a built/pushed image."
  type        = string
  default     = ""
}

variable "container_port" {
  description = "Port the backend container listens on."
  type        = number
  default     = 8000
}

variable "task_cpu" {
  description = "Fargate task CPU units (256 = .25 vCPU, 512 = .5 vCPU, ...)."
  type        = string
  default     = "512"
}

variable "task_memory" {
  description = "Fargate task memory in MiB."
  type        = string
  default     = "1024"
}

variable "desired_count" {
  description = "Number of ECS tasks to run."
  type        = number
  default     = 1
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the backend task's log group."
  type        = number
  default     = 14
}

variable "single_nat_gateway" {
  description = "Use one NAT Gateway for all private subnets (cheaper, not HA) instead of one per AZ."
  type        = bool
  default     = true
}
