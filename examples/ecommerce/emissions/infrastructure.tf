resource "aws_db_instance" "storedb" {
  allocated_storage    = 20
  engine               = "postgres"
  engine_version       = "15"
  instance_class       = "db.t4g.micro"
  db_name              = "StoreDb"
  skip_final_snapshot  = true
}

resource "aws_sqs_queue" "orderfulfillmentqueue" {
  name                      = "OrderFulfillmentQueue"
  message_retention_seconds = 86400
}
