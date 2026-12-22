# Optional AWS EKS development foundation

This is an unvalidated reference configuration. No AWS resources were provisioned. Terraform, Helm and a live Kubernetes cluster were unavailable in the build environment.

The configuration describes a two-AZ VPC, private node subnets, single NAT gateway, restricted API endpoint, EKS access entry, managed CPU node group and immutable ECR repository. A single NAT is a deliberate development cost/availability tradeoff. EBS CSI storage, workload identity, RDS, S3, remote state, network policy and managed secrets need additional implementation before enterprise adoption. Do not deploy the local SQLite application as a multi-replica production service.

Before any deployment:
1. Select an EKS-supported version for your region and authorized IAM principal.
2. Set restricted admin_cidr and review IAM and network requirements.
3. terraform init; terraform fmt -check; terraform validate; terraform plan.
4. Review all recurring EKS, EC2, NAT, storage and logging charges. Obtain explicit approval before apply.
5. Configure a supported storage class, publish an image to ECR and provision a secret through an approved method before deploying Helm.
6. Destroy lab resources when no longer required, after preserving any required data.

No cloud commands have been executed as part of this repository build.
