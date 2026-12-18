# Module `storage_bucket`

Creates a private S3 bucket: public access blocked, encryption at rest always on (SSE-S3 or KMS), versioning on by default.

Use it for: a bucket, object storage, file storage, backups, static assets, logs, a data lake.

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `name` | string | required | Globally unique bucket name |
| `versioning` | bool | `true` | Enable versioning |
| `kms_key_arn` | string | `null` | KMS key ARN (null = AES256) |
| `tags` | map(string) | required | Must contain `owner`, `environment`, `cost_center` |

## Outputs

`bucket_name`, `bucket_arn`

## Example

```hcl
module "assets" {
  source = "../modules/storage_bucket"
  name   = "orders-dev-assets"
  tags   = { owner = "team-orders", environment = "dev", cost_center = "cc-1234" }
}
```
