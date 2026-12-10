terraform {
  required_version = ">= 1.4"
}

variable "cluster" {
  type = string
  validation {
    condition     = can(regex("^idea-dr-[a-z0-9-]{1,20}$", var.cluster))
    error_message = "Use a unique disposable name starting with idea-dr-."
  }
}

variable "kubeconfig" {
  type = string
}

variable "node_image" {
  type    = string
  default = "kindest/node@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
}

variable "app_image" {
  type    = string
  default = "idea-finder:local"
}

resource "terraform_data" "disposable_cluster" {
  triggers_replace = [var.cluster, var.kubeconfig, var.node_image, var.app_image]

  provisioner "local-exec" {
    environment = {
      DR_CLUSTER    = var.cluster
      DR_KUBECONFIG = var.kubeconfig
      DR_NODE_IMAGE = var.node_image
      DR_APP_IMAGE  = var.app_image
    }
    interpreter = ["bash", "-euo", "pipefail", "-c"]
    command     = <<-EOT
      existing=$(timeout 30 kind get clusters)
      if grep -Fxq "$DR_CLUSTER" <<< "$existing"; then
        echo "Cluster name already exists; choose a fresh disposable name." >&2
        exit 1
      fi
      umask 077
      timeout 240 kind create cluster --name "$DR_CLUSTER" --image "$DR_NODE_IMAGE" \
        --kubeconfig "$DR_KUBECONFIG" --wait 120s
      timeout 180 kind load docker-image "$DR_APP_IMAGE" --name "$DR_CLUSTER"
    EOT
  }
}
