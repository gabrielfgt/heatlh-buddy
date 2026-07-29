output "resource_group" {
  description = "Resource group criado."
  value       = azurerm_resource_group.main.name
}

output "acr_login_server" {
  description = "Registry para o `az acr build`."
  value       = azurerm_container_registry.main.login_server
}

output "acr_name" {
  description = "Nome do ACR (o `-r` do `az acr build`)."
  value       = azurerm_container_registry.main.name
}

output "app_url" {
  description = "URL pública da UI clínica. Vazia enquanto deploy_app=false."
  value       = var.deploy_app ? "https://${azurerm_container_app.main[0].ingress[0].fqdn}" : ""
}

output "app_name" {
  description = "Nome do Container App (para `az containerapp update`)."
  value       = var.deploy_app ? azurerm_container_app.main[0].name : ""
}

output "openai_endpoint" {
  description = "AZURE_OPENAI_ENDPOINT."
  value       = azurerm_cognitive_account.openai.endpoint
}

output "openai_deployment" {
  description = "AZURE_OPENAI_DEPLOYMENT (nome do deployment, não do modelo)."
  value       = azurerm_cognitive_deployment.chat.name
}

output "language_endpoint" {
  description = "AZURE_LANGUAGE_ENDPOINT."
  value       = azurerm_cognitive_account.language.endpoint
}

output "speech_region" {
  description = "AZURE_SPEECH_REGION."
  value       = azurerm_resource_group.main.location
}

output "key_vault_url" {
  description = "AZURE_KEY_VAULT_URL. O app busca daqui os segredos ausentes do ambiente."
  value       = azurerm_key_vault.main.vault_uri
}

output "postgres_fqdn" {
  description = "Host do PostgreSQL Flexible Server."
  value       = azurerm_postgresql_flexible_server.main.fqdn
}

output "app_identity_client_id" {
  description = "AZURE_CLIENT_ID da identidade do app (necessário ao DefaultAzureCredential)."
  value       = azurerm_user_assigned_identity.app.client_id
}

output "ci_client_id" {
  description = "AZURE_CLIENT_ID para o secret do GitHub Actions."
  value       = var.github_repository == "" ? "" : azurerm_user_assigned_identity.ci[0].client_id
}

output "tenant_id" {
  description = "AZURE_TENANT_ID para o GitHub Actions."
  value       = data.azurerm_client_config.current.tenant_id
}

# Não é impresso: leia com `terraform output -raw demo_password` ou no Key Vault
# (segredo `demo-password`).
output "demo_password" {
  description = "Senha de acesso à UI."
  value       = local.demo_password
  sensitive   = true
}

output "database_url" {
  description = "DATABASE_URL completa (também no Key Vault como `database-url`)."
  value       = local.database_url
  sensitive   = true
}
