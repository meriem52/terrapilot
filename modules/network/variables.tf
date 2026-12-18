variable "name" {
  description = "Prefix used to name every resource of the network."
  type        = string
}

variable "cidr_block" {
  description = "CIDR block of the VPC."
  type        = string
  default     = "10.0.0.0/16"
}

variable "azs" {
  description = "Availability zones used by the subnets."
  type        = list(string)
  default     = ["eu-west-3a", "eu-west-3b"]
}

variable "private_subnets" {
  description = "CIDR blocks of the private subnets."
  type        = list(string)
  default     = ["10.0.1.0/24", "10.0.2.0/24"]
}

variable "public_subnets" {
  description = "CIDR blocks of the public subnets. Leave empty for a private-only network."
  type        = list(string)
  default     = []
}

variable "tags" {
  description = "Tags applied to every resource. Must include owner, environment and cost_center."
  type        = map(string)
}
