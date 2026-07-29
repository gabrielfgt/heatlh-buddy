# Azure AI: OpenAI (chat + embedding), Speech (STT pt-BR) e Language (TA4H).
#
# Os três são `azurerm_cognitive_account` com `kind` diferente. `custom_subdomain_name`
# é obrigatório para autenticação por Entra ID/Managed Identity — sem ele, só chave.

resource "azurerm_cognitive_account" "openai" {
  name                  = "aoai-${local.name}-${local.suffix}"
  location              = azurerm_resource_group.main.location
  resource_group_name   = azurerm_resource_group.main.name
  kind                  = "OpenAI"
  sku_name              = "S0"
  custom_subdomain_name = "aoai-${local.name}-${local.suffix}"
  tags                  = var.tags
}

# `capacity` é TPM/1000. Falha de quota aparece aqui, não na criação da conta.
resource "azurerm_cognitive_deployment" "chat" {
  name                 = replace(var.openai_chat_model, ".", "")
  cognitive_account_id = azurerm_cognitive_account.openai.id

  model {
    format  = "OpenAI"
    name    = var.openai_chat_model
    version = var.openai_chat_model_version
  }

  sku {
    name     = "GlobalStandard"
    capacity = var.openai_chat_capacity
  }
}

resource "azurerm_cognitive_deployment" "embedding" {
  count                = var.openai_embedding_model == "" ? 0 : 1
  name                 = var.openai_embedding_model
  cognitive_account_id = azurerm_cognitive_account.openai.id

  model {
    format = "OpenAI"
    name   = var.openai_embedding_model
    # Embeddings têm versão "1"; o serviço resolve a revisão corrente.
    version = "1"
  }

  sku {
    name     = "Standard"
    capacity = var.openai_embedding_capacity
  }
}

# O SDK de Speech autentica por chave + região; não há caminho de MI equivalente,
# então a chave vai para o Key Vault e o app a consome por referência.
resource "azurerm_cognitive_account" "speech" {
  name                  = "spch-${local.name}-${local.suffix}"
  location              = azurerm_resource_group.main.location
  resource_group_name   = azurerm_resource_group.main.name
  kind                  = "SpeechServices"
  sku_name              = "S0"
  custom_subdomain_name = "spch-${local.name}-${local.suffix}"
  tags                  = var.tags
}

# Text Analytics for Health. Atenção: `pt` é PREVIEW no TA4H (só inglês é GA) —
# o código já degrada para léxico local pt-BR e declara isso na proveniência.
resource "azurerm_cognitive_account" "language" {
  name                  = "lang-${local.name}-${local.suffix}"
  location              = azurerm_resource_group.main.location
  resource_group_name   = azurerm_resource_group.main.name
  kind                  = "TextAnalytics"
  sku_name              = "S0"
  custom_subdomain_name = "lang-${local.name}-${local.suffix}"
  tags                  = var.tags
}

# A identidade do app chama o Azure OpenAI sem chave nenhuma.
resource "azurerm_role_assignment" "app_openai_user" {
  scope                = azurerm_cognitive_account.openai.id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

# TA4H também aceita Entra ID quando o custom subdomain existe.
resource "azurerm_role_assignment" "app_language_user" {
  scope                = azurerm_cognitive_account.language.id
  role_definition_name = "Cognitive Services Language Reader"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}
