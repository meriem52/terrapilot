terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = "eu-west-3"
}

locals {
  tags = { owner = "team-orders", environment = "dev", cost_center = "cc-1234" }
}

module "network" {
  source         = "{MODULES}/network"
  name           = "orders-dev"
  public_subnets = ["10.0.101.0/24"]
  tags           = local.tags
}

module "assets" {
  source = "{MODULES}/storage_bucket"
  name   = "orders-dev-assets"
  tags   = local.tags
}

module "api" {
  source        = "{MODULES}/compute_instance"
  name          = "orders-api-dev"
  ami_id        = "ami-0123456789abcdef0"
  vpc_id        = module.network.vpc_id
  subnet_id     = module.network.public_subnet_ids[0]
  public_ip     = true
  ingress_rules = [{ description = "HTTPS", port = 443, cidr_blocks = ["0.0.0.0/0"] }]
  tags          = local.tags
}
