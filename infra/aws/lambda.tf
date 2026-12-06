resource "random_password" "api_key" {
  length  = 40
  special = false
}

resource "aws_secretsmanager_secret" "api_key" {
  # checkov:skip=CKV2_AWS_57: an API key for a demo; rotate by tainting random_password.api_key
  # checkov:skip=CKV_AWS_149: the AWS-managed key is used; a customer-managed key costs $1/month
  name_prefix             = "${var.project}-api-key-"
  description             = "API key clients send in the X-API-Key header"
  recovery_window_in_days = 0 # delete immediately on teardown, so a redeploy can reuse the name
}

resource "aws_secretsmanager_secret_version" "api_key" {
  secret_id     = aws_secretsmanager_secret.api_key.id
  secret_string = random_password.api_key.result
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${var.project}-lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

# CloudWatch Logs plus the network interfaces a function needs to run inside a VPC.
resource "aws_iam_role_policy_attachment" "lambda_vpc" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

data "aws_iam_policy_document" "lambda_secrets" {
  statement {
    actions = ["secretsmanager:GetSecretValue"]
    resources = [
      aws_rds_cluster.main.master_user_secret[0].secret_arn,
      aws_secretsmanager_secret.api_key.arn,
    ]
  }
}

resource "aws_iam_role_policy" "lambda_secrets" {
  name   = "read-secrets"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda_secrets.json
}

resource "aws_cloudwatch_log_group" "lambda" {
  # checkov:skip=CKV_AWS_158: the AWS-managed key is used; logs hold IDs and outcomes, never messages
  # checkov:skip=CKV_AWS_338: 14 days is enough for a demo; raise log_retention_days for production
  name              = "/aws/lambda/${var.project}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "api" {
  # checkov:skip=CKV_AWS_116: API Gateway calls the function synchronously; a DLQ applies to async calls only
  # checkov:skip=CKV_AWS_272: code signing is not set up for this demo
  # checkov:skip=CKV_AWS_173: environment variables hold no secrets, only names and ARNs
  # checkov:skip=CKV_AWS_115: concurrency is limited by API Gateway throttling instead (see api.tf)
  # checkov:skip=CKV_AWS_50: X-Ray tracing is not enabled for this demo
  function_name    = var.project
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  architectures    = ["arm64"] # Graviton: about 20% cheaper per GB-second than x86
  handler          = "hl7_fhir_bridge.aws_lambda.handler"
  filename         = var.lambda_zip
  source_code_hash = filebase64sha256(var.lambda_zip)
  memory_size      = 512
  # Just under API Gateway's 30-second limit, with room for a paused database to resume.
  timeout = 29

  vpc_config {
    subnet_ids         = aws_subnet.private[*].id
    security_group_ids = [aws_security_group.lambda.id]
  }

  environment {
    variables = {
      DB_HOST            = aws_rds_cluster.main.endpoint
      DB_NAME            = aws_rds_cluster.main.database_name
      DB_SECRET_ARN      = aws_rds_cluster.main.master_user_secret[0].secret_arn
      API_KEY_SECRET_ARN = aws_secretsmanager_secret.api_key.arn
      SOURCE_TIMEZONE    = var.source_timezone
      EMIT_EMF_METRICS   = "1"
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy_attachment.lambda_vpc,
    aws_iam_role_policy.lambda_secrets,
  ]
}
