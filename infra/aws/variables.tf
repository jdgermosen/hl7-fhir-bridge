variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "project" {
  description = "Project name used in resource names."
  type        = string
  default     = "hl7-fhir-bridge"
}

variable "lambda_zip" {
  description = "Path to the Lambda package built by scripts/build_lambda.sh."
  type        = string
  default     = "../../build/lambda.zip"
}

variable "vpc_cidr" {
  description = "Address range of the VPC."
  type        = string
  default     = "10.42.0.0/16"
}

variable "aurora_engine_version" {
  description = "Aurora PostgreSQL version at creation. Pausing to 0 ACU needs 16.3 or later."
  type        = string
  default     = "16.15" # checked with `aws rds describe-db-engine-versions` in Dec 2026
}

variable "aurora_max_capacity" {
  description = "Maximum Aurora Serverless v2 capacity in ACUs (1 ACU is about 2 GiB of memory)."
  type        = number
  default     = 2
}

variable "aurora_seconds_until_auto_pause" {
  description = "Idle seconds before the database pauses and stops costing compute."
  type        = number
  default     = 600
}

variable "source_timezone" {
  description = "Time zone of the sending system, for HL7 times sent without a UTC offset."
  type        = string
  default     = "America/New_York"
}

variable "api_rate_limit" {
  description = "Steady-state requests per second allowed through API Gateway."
  type        = number
  default     = 10
}

variable "api_burst_limit" {
  description = "Request burst allowed through API Gateway."
  type        = number
  default     = 20
}

variable "log_retention_days" {
  description = "How long CloudWatch keeps logs."
  type        = number
  default     = 14
}

variable "alarm_email" {
  description = "Email address for alarm notifications. Empty: alarms go to the SNS topic only."
  type        = string
  default     = ""
}
