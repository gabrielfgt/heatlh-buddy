variable "subscription_id" {
  description = "Subscription do Azure onde tudo será criado. `az account show --query id -o tsv`."
  type        = string
}

variable "location" {
  description = <<-EOT
    Região de TODOS os recursos. East US 2 foi escolhida pelo catálogo de modelos e
    pela quota de Azure OpenAI — decisão consciente que faz dado clínico sair do
    Brasil, registrada em docs/relatorio_tecnico.md.
  EOT
  type        = string
  default     = "eastus2"
}

variable "name_prefix" {
  description = "Prefixo dos nomes. Só letras minúsculas e dígitos (limitação de ACR e Key Vault)."
  type        = string
  default     = "healthbuddy"

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{2,14}$", var.name_prefix))
    error_message = "Use 3 a 15 caracteres, começando por letra, apenas [a-z0-9]."
  }
}

variable "tags" {
  description = "Tags aplicadas a todos os recursos."
  type        = map(string)
  default = {
    application = "health-buddy"
    managed_by  = "terraform"
    data_class  = "phi"
  }
}

# --------------------------------------------------------------------- Azure OpenAI
variable "openai_chat_model" {
  description = "Modelo de chat. NÃO usar gpt-4o (aposentado no Azure OpenAI em 2026)."
  type        = string
  default     = "gpt-4.1"
}

variable "openai_chat_model_version" {
  description = <<-EOT
    Versão do modelo na região. Confira antes do apply:
    az cognitiveservices account list-models -g <rg> -n <conta> \
      --query "[?name=='gpt-4.1'].version" -o tsv
  EOT
  type        = string
  default     = "2025-04-14"
}

variable "openai_chat_capacity" {
  description = <<-EOT
    Capacidade do deployment em milhares de tokens por minuto (TPM). É AQUI que o
    deploy costuma reprovar: a conta cria e o deployment falha por falta de quota.
    Confira com: az cognitiveservices usage list -l eastus2
  EOT
  type        = number
  default     = 30
}

variable "openai_embedding_model" {
  description = "Modelo de embedding do RAG. Vazio desabilita o deployment."
  type        = string
  default     = "text-embedding-3-small"
}

variable "openai_embedding_capacity" {
  description = "Capacidade (TPM/1000) do deployment de embedding."
  type        = number
  default     = 30
}

# ------------------------------------------------------------------------ Postgres
variable "postgres_sku" {
  description = "SKU do PostgreSQL Flexible Server. B_Standard_B1ms é o mais barato utilizável."
  type        = string
  default     = "B_Standard_B1ms"
}

variable "postgres_storage_mb" {
  description = "Armazenamento do Postgres em MB (mínimo 32768)."
  type        = number
  default     = 32768
}

variable "postgres_backup_retention_days" {
  description = "Retenção de backup do Postgres em dias."
  type        = number
  default     = 7
}

variable "postgres_admin_login" {
  description = "Usuário administrador do Postgres."
  type        = string
  default     = "hbadmin"
}

# ----------------------------------------------------------------- Container App
variable "deploy_app" {
  description = <<-EOT
    Cria o Container App. Deixe `false` no primeiro apply: o ACR nasce vazio e não
    há imagem para subir. Ordem correta no runbook (docs/deploy_azure.md):
      1. apply com deploy_app=false
      2. az acr build ...
      3. apply com deploy_app=true e container_image=<tag>
  EOT
  type        = bool
  default     = false
}

variable "container_image" {
  description = "Imagem completa, ex.: healthbuddyxxxx.azurecr.io/health-buddy:media-2026-07-28."
  type        = string
  default     = ""
}

variable "container_cpu" {
  description = "vCPU por réplica. A imagem `media` (MediaPipe/YOLO) quer 1.0 ou mais."
  type        = number
  default     = 1.0
}

variable "container_memory" {
  description = "Memória por réplica. Container Apps exige a razão 1 vCPU : 2Gi."
  type        = string
  default     = "2Gi"
}

variable "min_replicas" {
  description = "Réplicas mínimas. 1 evita cold start de ~30s na imagem com visão."
  type        = number
  default     = 1
}

variable "max_replicas" {
  description = "Réplicas máximas. O estado é compartilhado no Postgres, então escalar é seguro."
  type        = number
  default     = 3
}

# ------------------------------------------------------------------ aplicação
variable "demo_password" {
  description = "Senha dos usuários da UI. Vazio gera uma aleatória (veja nos outputs/Key Vault)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "alert_webhook_url" {
  description = <<-EOT
    Webhook do Teams/Slack que recebe o alerta clínico. Vazio significa que NINGUÉM
    é notificado — o alerta fica só na trilha de auditoria, e `doctor` reporta a
    capacidade `alerting` como ausente.
  EOT
  type        = string
  default     = ""
  sensitive   = true
}

variable "allow_synthetic_examples" {
  description = "Botões de 'analisar exemplo' na UI. `false` em produção clínica."
  type        = bool
  default     = false
}

# ------------------------------------------------------------------------- CI/CD
variable "github_repository" {
  description = <<-EOT
    `org/repo` para criar a federated credential do GitHub Actions (OIDC, sem
    segredo no repositório). Vazio não cria nada.
  EOT
  type        = string
  default     = ""
}

variable "github_branch" {
  description = "Branch autorizada a assumir a identidade via OIDC."
  type        = string
  default     = "main"
}
