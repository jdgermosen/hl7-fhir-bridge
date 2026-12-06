# A private network with no internet access at all: no internet gateway, no NAT.
# The Lambda function reaches only the database and, through a VPC endpoint, Secrets Manager.

data "aws_availability_zones" "available" {
  # checkov:skip=CKV_AWS_394: only the first two zones are used, and Local Zones are excluded below
  state = "available"

  filter {
    name   = "opt-in-status"
    values = ["opt-in-not-required"] # regular Availability Zones, not Local Zones
  }
}

locals {
  azs = slice(data.aws_availability_zones.available.names, 0, 2)
}

resource "aws_vpc" "main" {
  # checkov:skip=CKV2_AWS_11: VPC flow logs cost money per GB; no internet path exists to monitor
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true # needed for the private DNS name of the VPC endpoint

  tags = { Name = var.project }
}

# Aurora requires subnets in at least two Availability Zones.
resource "aws_subnet" "private" {
  count             = 2
  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(var.vpc_cidr, 8, count.index)
  availability_zone = local.azs[count.index]

  tags = { Name = "${var.project}-private-${local.azs[count.index]}" }
}

# The default security group allows all traffic between its members; leave it with no rules.
resource "aws_default_security_group" "default" {
  vpc_id = aws_vpc.main.id
}

resource "aws_security_group" "lambda" {
  name        = "${var.project}-lambda"
  description = "Lambda function: outbound to the database and Secrets Manager only"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "database" {
  name        = "${var.project}-database"
  description = "Aurora: inbound from the Lambda function only"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "endpoints" {
  name        = "${var.project}-endpoints"
  description = "VPC endpoints: HTTPS from the Lambda function only"
  vpc_id      = aws_vpc.main.id
}

resource "aws_vpc_security_group_egress_rule" "lambda_to_database" {
  security_group_id            = aws_security_group.lambda.id
  description                  = "Postgres"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.database.id
}

resource "aws_vpc_security_group_egress_rule" "lambda_to_endpoints" {
  security_group_id            = aws_security_group.lambda.id
  description                  = "HTTPS to VPC endpoints"
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  referenced_security_group_id = aws_security_group.endpoints.id
}

resource "aws_vpc_security_group_ingress_rule" "database_from_lambda" {
  security_group_id            = aws_security_group.database.id
  description                  = "Postgres from the Lambda function"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.lambda.id
}

resource "aws_vpc_security_group_ingress_rule" "endpoints_from_lambda" {
  security_group_id            = aws_security_group.endpoints.id
  description                  = "HTTPS from the Lambda function"
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  referenced_security_group_id = aws_security_group.lambda.id
}

# Interface endpoints cost about $7.30 a month per Availability Zone, so this one has a network
# interface in one zone only. If that zone fails, secrets can't be read at cold start; for a demo
# that's an acceptable trade-off. In production, use both zones.
resource "aws_vpc_endpoint" "secretsmanager" {
  vpc_id              = aws_vpc.main.id
  service_name        = "com.amazonaws.${var.region}.secretsmanager"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [aws_subnet.private[0].id]
  security_group_ids  = [aws_security_group.endpoints.id]

  tags = { Name = "${var.project}-secretsmanager" }
}
