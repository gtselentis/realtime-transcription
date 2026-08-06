data "aws_iam_policy_document" "ecs_tasks_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# Execution role: what ECS/Fargate itself needs to pull the image from ECR
# and ship container logs to CloudWatch. Not used by application code.
resource "aws_iam_role" "execution" {
  name               = "${local.name_prefix}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume_role.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# Task role: assumed by the running application code via the standard AWS
# credential chain (IMDS) - this is what the amazon-transcribe SDK picks up.
# No static credentials anywhere.
resource "aws_iam_role" "task" {
  name               = "${local.name_prefix}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume_role.json
}

data "aws_iam_policy_document" "transcribe_streaming" {
  statement {
    actions = ["transcribe:StartStreamTranscription"]
    # transcribe:StartStreamTranscription has no resource-level permissions
    # support (confirmed against the IAM action reference) - "*" is correct
    # here, not an over-broad grant. Do not try to scope this down further.
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "task_transcribe" {
  name   = "${local.name_prefix}-transcribe-streaming"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.transcribe_streaming.json
}
