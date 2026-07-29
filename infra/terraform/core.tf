# Base compartilhada: resource group, observabilidade, registry e identidade.

data "azurerm_client_config" "current" {}

# Sufixo para os nomes globalmente únicos (ACR, Key Vault, subdomínio de Cognitive).
resource "random_string" "suffix" {
  length  = 6
  lower   = true
  upper   = false
  numeric = true
  special = false
}

locals {
  suffix = random_string.suffix.result
  name   = var.name_prefix
  # Nome curto para recursos com limite apertado de caracteres.
  short = substr("${var.name_prefix}${local.suffix}", 0, 24)
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name}-${var.location}"
  location = var.location
  tags     = var.tags
}

# Exigido pelo Container Apps Environment — não é opcional.
resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${local.name}-${local.suffix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = var.tags
}

resource "azurerm_container_registry" "main" {
  name                = "${local.name}${local.suffix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  sku                 = "Basic"
  # Autenticação do Container App é por Managed Identity (AcrPull), não por senha.
  admin_enabled = false
  tags          = var.tags
}

# Identidade única do app: acessa Azure OpenAI, Key Vault e ACR sem nenhuma chave
# no ambiente. É o que `AZURE_USE_MANAGED_IDENTITY=true` consome no código.
resource "azurerm_user_assigned_identity" "app" {
  name                = "id-${local.name}-app"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = var.tags
}

resource "azurerm_role_assignment" "app_acr_pull" {
  scope                = azurerm_container_registry.main.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}
