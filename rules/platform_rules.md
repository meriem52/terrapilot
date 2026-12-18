# Platform rules for generated Terraform

These rules are checked automatically on the plan (see `terrapilot/policy.py` and `policies/terraform.rego`).
The agent reads them before writing any configuration.

1. **Use the platform modules.** Networks, buckets and instances are created through `modules/network`,
   `modules/storage_bucket` and `modules/compute_instance`, never with raw resources.
2. **Mandatory tags.** Every taggable resource carries `owner`, `environment` and `cost_center`.
   `environment` is one of `dev`, `staging`, `prod`.
3. **Allowed regions.** Only `eu-west-3` (Paris) and `eu-west-1` (Ireland).
4. **Encryption at rest.** Buckets and disks are always encrypted. The modules do it by default; do not turn it off.
5. **No public storage.** A bucket is never public. Public content goes behind a CDN, which is out of scope here.
6. **Network exposure.** SSH (port 22) and RDP (port 3389) are never open to `0.0.0.0/0`.
   Only HTTP (80) and HTTPS (443) may be open to the internet.
7. **Instance sizes.** In `dev`, only `t3.micro`, `t3.small` and `t3.medium`.
8. **No destruction without a human.** A plan that deletes or replaces a resource is blocked until a person approves it.
9. **Secrets.** No password, key or token is written in a `.tf` file. Use variables marked `sensitive` or a secrets manager.
