# Module `compute_instance`

Creates one EC2 instance with its security group: encrypted root disk, IMDSv2 enforced, detailed monitoring, outbound HTTPS only.

Use it for: a VM, a virtual machine, a server, an instance, an API host, a worker, a bastion.

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `name` | string | required | Instance name |
| `ami_id` | string | required | AMI ID |
| `instance_type` | string | `t3.small` | Size (dev: t3.micro, t3.small, t3.medium) |
| `vpc_id` | string | required | VPC ID (from module `network`) |
| `subnet_id` | string | required | Subnet ID (from module `network`) |
| `public_ip` | bool | `false` | Attach a public IP (needs a public subnet) |
| `disk_size_gb` | number | `20` | Root disk size |
| `ingress_rules` | list(object) | `[]` | `{ description, port, cidr_blocks }` per rule |
| `tags` | map(string) | required | Must contain `owner`, `environment`, `cost_center` |

## Outputs

`instance_id`, `private_ip`, `public_ip`

## Example

```hcl
module "api" {
  source        = "../modules/compute_instance"
  name          = "orders-api-dev"
  ami_id        = var.ami_id
  vpc_id        = module.network.vpc_id
  subnet_id     = module.network.public_subnet_ids[0]
  public_ip     = true
  ingress_rules = [{ description = "HTTPS", port = 443, cidr_blocks = ["0.0.0.0/0"] }]
  tags          = { owner = "team-orders", environment = "dev", cost_center = "cc-1234" }
}
```
