# Replaces a NAT Gateway: the ECS tasks in the private subnets have no route
# to the internet at all (see vpc.tf), so every AWS service they talk to -
# Transcribe streaming, ECR (image pulls), CloudWatch Logs (log shipping) -
# is reached over a private VPC endpoint instead. Amazon Transcribe
# streaming supports PrivateLink:
# https://docs.aws.amazon.com/transcribe/latest/dg/vpc-interface-endpoints.html

resource "aws_security_group" "vpc_endpoints" {
  name_prefix = "${local.name_prefix}-vpce-"
  vpc_id      = aws_vpc.this.id

  ingress {
    description     = "HTTPS from the ECS tasks"
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    security_groups = [aws_security_group.ecs_service.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${local.name_prefix}-vpce" }

  lifecycle {
    create_before_destroy = true
  }
}

# Interface endpoints (ENIs in the private subnets, one per AZ). private_dns_enabled
# means the SDKs keep using the standard AWS hostnames (e.g.
# transcribestreaming.<region>.amazonaws.com) unchanged - they just resolve
# to the endpoint's private IPs instead of a public one. No application or
# SDK config changes needed.
locals {
  interface_endpoint_services = [
    "transcribestreaming", # Amazon Transcribe streaming API
    "ecr.api",             # ECR: image manifest/auth (GetAuthorizationToken etc.)
    "ecr.dkr",             # ECR: image layer pull protocol
    "logs",                # CloudWatch Logs: awslogs driver log shipping
  ]
}

resource "aws_vpc_endpoint" "interface" {
  for_each = toset(local.interface_endpoint_services)

  vpc_id              = aws_vpc.this.id
  service_name        = "com.amazonaws.${var.aws_region}.${each.value}"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = aws_subnet.private[*].id
  security_group_ids  = [aws_security_group.vpc_endpoints.id]
  private_dns_enabled = true

  tags = { Name = "${local.name_prefix}-vpce-${each.value}" }
}

# Gateway endpoint (route-table based, no ENIs/hourly cost) for S3 - ECR
# image layers are actually stored in and pulled from S3, so this is
# required alongside the ecr.api/ecr.dkr interface endpoints above, not
# optional. Attaches to the private route table via route_table_ids.
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.this.id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]

  tags = { Name = "${local.name_prefix}-vpce-s3" }
}
