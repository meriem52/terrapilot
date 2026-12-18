variable "name" {
  description = "Name of the instance."
  type        = string
}

variable "ami_id" {
  description = "AMI of the instance."
  type        = string
}

variable "instance_type" {
  description = "Instance size. Allowed in dev: t3.micro, t3.small, t3.medium."
  type        = string
  default     = "t3.small"
}

variable "vpc_id" {
  description = "VPC where the instance runs."
  type        = string
}

variable "subnet_id" {
  description = "Subnet where the instance runs."
  type        = string
}

variable "public_ip" {
  description = "Give the instance a public IP address."
  type        = bool
  default     = false
}

variable "disk_size_gb" {
  description = "Size of the encrypted root disk, in GB."
  type        = number
  default     = 20
}

variable "ingress_rules" {
  description = "Allowed inbound TCP ports. SSH (22) must never be open to 0.0.0.0/0."
  type = list(object({
    description = string
    port        = number
    cidr_blocks = list(string)
  }))
  default = []
}

variable "tags" {
  description = "Tags applied to every resource. Must include owner, environment and cost_center."
  type        = map(string)
}
