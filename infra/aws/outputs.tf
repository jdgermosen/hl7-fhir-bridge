output "api_url" {
  description = "Base URL of the API."
  value       = aws_apigatewayv2_stage.default.invoke_url
}

output "api_key_secret_arn" {
  description = "Secret holding the API key. Read it with `make api-key`."
  value       = aws_secretsmanager_secret.api_key.arn
}

output "function_name" {
  value = aws_lambda_function.api.function_name
}

output "alarm_topic_arn" {
  value = aws_sns_topic.alarms.arn
}
