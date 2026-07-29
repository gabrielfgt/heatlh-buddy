# Estado: PostgreSQL Flexible Server + Key Vault.
#
# Postgres é o que permite mais de uma réplica: pacientes, análises, fusão, eventos
# e trilha de auditoria são compartilhados (ver src/health_buddy/store/db.py).
#
# Os nomes dos segredos no vault são kebab-case porque é assim que
# `config.resolve_secrets()` os procura — o vault não é enfeite, o app lê dele.

resource "random_password" "postgres" {
  length      = 32
  special     = true
  min_special = 2
  # O driver monta a URL com estes caracteres; barra e arroba quebrariam o parsing.
  override_special = "!#%*-_=+"
}

resource "random_password" "app_secret" {
  length  = 64
  special = false
}

resource "random_password" "demo" {
  length      = 24
  special     = true
  min_special = 2
  min_upper   = 2
  min_numeric = 2
}

locals {
  demo_password = var.demo_password != "" ? var.demo_password : random_password.demo.result

  database_url = join("", [
    "postgresql+psycopg://",
    var.postgres_admin_login, ":", urlencode(random_password.postgres.result),
    "@", azurerm_postgresql_flexible_server.main.fqdn,
    ":5432/", azurerm_postgresql_flexible_server_database.main.name,
    "?sslmode=require",
  ])
}

resource "azurerm_postgresql_flexible_server" "main" {
  name                          = "pg-${local.name}-${local.suffix}"
  resource_group_name           = azurerm_resource_group.main.name
  location                      = azurerm_resource_group.main.location
  version                       = "16"
  administrator_login           = var.postgres_admin_login
  administrator_password        = random_password.postgres.result
  sku_name                      = var.postgres_sku
  storage_mb                    = var.postgres_storage_mb
  backup_retention_days         = var.postgres_backup_retention_days
  geo_redundant_backup_enabled  = false
  public_network_access_enabled = true
  zone                          = "1"
  tags                          = var.tags

  lifecycle {
    # `zone` e `storage_mb` sofrem drift por autogrow/rebalanceamento do serviço.
    ignore_changes = [zone, storage_mb]
  }
}

resource "azurerm_postgresql_flexible_server_database" "main" {
  name      = "healthbuddy"
  server_id = azurerm_postgresql_flexible_server.main.id
  collation = "en_US.utf8"
  charset   = "utf8"

  lifecycle {
    # Derrubar o banco clínico por um rename em arquivo não é aceitável.
    prevent_destroy = true
  }
}

# Container Apps sem VNet sai por IPs públicos do Azure. `0.0.0.0` é a convenção
# do Azure para "serviços do Azure", NÃO para a internet inteira.
# Endurecimento (fase 3): VNet integrada + Private Endpoint, e esta regra sai.
resource "azurerm_postgresql_flexible_server_firewall_rule" "azure_services" {
  name             = "permitir-servicos-azure"
  server_id        = azurerm_postgresql_flexible_server.main.id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}

resource "azurerm_postgresql_flexible_server_configuration" "require_tls" {
  name      = "require_secure_transport"
  server_id = azurerm_postgresql_flexible_server.main.id
  value     = "ON"
}

# ------------------------------------------------------------------- Key Vault
resource "azurerm_key_vault" "main" {
  name                     = "kv-${substr(local.short, 0, 21)}"
  location                 = azurerm_resource_group.main.location
  resource_group_name      = azurerm_resource_group.main.name
  tenant_id                = data.azurerm_client_config.current.tenant_id
  sku_name                 = "standard"
  purge_protection_enabled = true
  # RBAC em vez de access policies: mesma superfície de permissão do resto.
  rbac_authorization_enabled = true
  soft_delete_retention_days = 30
  tags                       = var.tags
}

# Quem roda o apply precisa poder escrever os segredos abaixo. Exige
# `User Access Administrator` (ou Owner) no escopo — ver docs/deploy_azure.md.
resource "azurerm_role_assignment" "deployer_kv_admin" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "app_kv_reader" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

locals {
  # Chave = nome no vault, exatamente como `config._VAULT_SECRETS` espera.
  secrets = merge(
    {
      "database-url"        = local.database_url
      "hb-secret-key"       = random_password.app_secret.result
      "demo-password"       = local.demo_password
      "azure-speech-key"    = azurerm_cognitive_account.speech.primary_access_key
      "azure-language-key"  = azurerm_cognitive_account.language.primary_access_key
      "postgres-admin-pass" = random_password.postgres.result
    },
    var.alert_webhook_url == "" ? {} : { "alert-webhook-url" = var.alert_webhook_url },
  )
}

resource "azurerm_key_vault_secret" "app" {
  for_each = local.secrets

  name         = each.key
  value        = each.value
  key_vault_id = azurerm_key_vault.main.id

  # Sem isto, o primeiro apply corre contra a propagação do RBAC e falha com 403.
  depends_on = [azurerm_role_assignment.deployer_kv_admin]
}
