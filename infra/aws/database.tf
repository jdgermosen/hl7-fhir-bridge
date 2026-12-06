# Aurora PostgreSQL Serverless v2 that pauses to 0 ACU when idle, so a demo stack costs almost
# nothing between uses. The trade-off: the first request after a pause waits several seconds
# while the database resumes (the app allows 30 seconds to connect).

resource "aws_db_subnet_group" "main" {
  name       = var.project
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_rds_cluster" "main" {
  # checkov:skip=CKV_AWS_139: deletion protection off so `make destroy` can tear the demo down
  # checkov:skip=CKV_AWS_162: IAM database auth would need a bootstrap step to create the role
  # checkov:skip=CKV_AWS_324: log exports are not enabled to keep the demo cost near zero
  # checkov:skip=CKV_AWS_327: the AWS-managed key is used; a customer-managed key costs $1/month
  # checkov:skip=CKV2_AWS_27: statement logging would write patient data from SQL parameters to logs
  # checkov:skip=CKV2_AWS_8: one day of automated backups; no separate AWS Backup plan for a demo
  cluster_identifier = var.project
  engine             = "aurora-postgresql"
  engine_mode        = "provisioned" # Serverless v2 runs as "provisioned" with db.serverless
  engine_version     = var.aurora_engine_version
  database_name      = "hl7bridge"
  master_username    = "hl7bridge_admin"

  # RDS creates the password and keeps it in Secrets Manager; it never appears in Terraform.
  manage_master_user_password = true

  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [aws_security_group.database.id]
  storage_encrypted      = true

  serverlessv2_scaling_configuration {
    min_capacity             = 0
    max_capacity             = var.aurora_max_capacity
    seconds_until_auto_pause = var.aurora_seconds_until_auto_pause
  }

  backup_retention_period = 1
  copy_tags_to_snapshot   = true
  skip_final_snapshot     = true
  deletion_protection     = false

  lifecycle {
    # AWS applies minor version upgrades itself (auto_minor_version_upgrade below); without
    # this, the next plan would try to change the version back.
    ignore_changes = [engine_version]
  }
}

resource "aws_rds_cluster_instance" "main" {
  # checkov:skip=CKV_AWS_118: enhanced monitoring adds cost; CloudWatch metrics are enough here
  # checkov:skip=CKV_AWS_353: Performance Insights is not needed for a demo
  identifier                 = "${var.project}-1"
  cluster_identifier         = aws_rds_cluster.main.id
  instance_class             = "db.serverless"
  engine                     = aws_rds_cluster.main.engine
  db_subnet_group_name       = aws_db_subnet_group.main.name
  publicly_accessible        = false
  auto_minor_version_upgrade = true
}
