# Module `network`

Creates a VPC with private subnets and, optionally, public subnets with an internet gateway.
The default security group of the VPC is emptied (deny all).

Use it for: a VPC, a network, subnets, an isolated environment, a private network for an application.

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `name` | string | required | Prefix for resource names |
| `cidr_block` | string | `10.0.0.0/16` | VPC CIDR |
| `azs` | list(string) | `["eu-west-3a", "eu-west-3b"]` | Availability zones |
| `private_subnets` | list(string) | two /24 | Private subnet CIDRs |
| `public_subnets` | list(string) | `[]` | Public subnet CIDRs (creates an internet gateway) |
| `tags` | map(string) | required | Must contain `owner`, `environment`, `cost_center` |

## Outputs

`vpc_id`, `private_subnet_ids`, `public_subnet_ids`

## Example

```hcl
module "network" {
  source = "../modules/network"
  name   = "orders-dev"
  tags   = { owner = "team-orders", environment = "dev", cost_center = "cc-1234" }
}
```
