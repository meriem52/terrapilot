variable "name" {
  description = "Globally unique name of the bucket."
  type        = string
}

variable "versioning" {
  description = "Keep previous versions of every object."
  type        = bool
  default     = true
}

variable "kms_key_arn" {
  description = "KMS key used for encryption. Null means SSE-S3 (AES256)."
  type        = string
  default     = null
}

variable "tags" {
  description = "Tags applied to every resource. Must include owner, environment and cost_center."
  type        = map(string)
}
