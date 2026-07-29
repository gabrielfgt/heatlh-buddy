# Container Apps Environment + o app, com Managed Identity e referências ao Key Vault.
#
# `deploy_app=false` no primeiro apply: o ACR nasce vazio e não existe imagem para
# subir. As probes usam os endpoints que o código já expõe — `/healthz` (processo
# vivo) e `/readyz` (banco + capacidades), que são coisas diferentes de propósito.

resource "azurerm_container_app_environment" "main" {
  name                       = "cae-${local.name}-${local.suffix}"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id
  tags                       = var.tags
}

locals {
  app_port = 8501 # EXPOSE do Dockerfile

  # Variáveis não sensíveis. As sensíveis entram por `secret_name`, abaixo.
  app_env = {
    HB_ENV = "production"
    # Sem isto, DefaultAzureCredential não sabe QUAL identidade atribuída usar.
    AZURE_CLIENT_ID            = azurerm_user_assigned_identity.app.client_id
    AZURE_USE_MANAGED_IDENTITY = "true"

    LLM_PROVIDER             = "azure"
    AZURE_OPENAI_ENDPOINT    = azurerm_cognitive_account.openai.endpoint
    AZURE_OPENAI_DEPLOYMENT  = azurerm_cognitive_deployment.chat.name
    AZURE_OPENAI_API_VERSION = "2024-10-21"
    LLM_MODEL                = var.openai_chat_model

    SPEECH_PROVIDER         = "azure"
    AZURE_SPEECH_REGION     = azurerm_resource_group.main.location
    LANGUAGE_PROVIDER       = "azure"
    AZURE_LANGUAGE_ENDPOINT = azurerm_cognitive_account.language.endpoint
    AZURE_LANGUAGE_CODE     = "pt"

    AZURE_KEY_VAULT_URL = azurerm_key_vault.main.vault_uri

    SEED_DEMO_PATIENTS       = "false"
    ALLOW_SYNTHETIC_EXAMPLES = tostring(var.allow_synthetic_examples)
    ALERT_MIN_BAND           = "amber"
    YOLO_WEIGHTS             = "/opt/models/yolov8n.pt"
    PORT                     = tostring(local.app_port)
  }

  # Nome do segredo no Container App → nome no Key Vault.
  app_secrets = merge(
    {
      "database-url"       = "database-url"
      "hb-secret-key"      = "hb-secret-key"
      "demo-password"      = "demo-password"
      "azure-speech-key"   = "azure-speech-key"
      "azure-language-key" = "azure-language-key"
    },
    var.alert_webhook_url == "" ? {} : { "alert-webhook-url" = "alert-webhook-url" },
  )

  # Segredo no app → variável de ambiente que o código lê.
  secret_env = merge(
    {
      DATABASE_URL       = "database-url"
      HB_SECRET_KEY      = "hb-secret-key"
      DEMO_PASSWORD      = "demo-password"
      AZURE_SPEECH_KEY   = "azure-speech-key"
      AZURE_LANGUAGE_KEY = "azure-language-key"
    },
    var.alert_webhook_url == "" ? {} : { ALERT_WEBHOOK_URL = "alert-webhook-url" },
  )
}

resource "azurerm_container_app" "main" {
  count = var.deploy_app ? 1 : 0

  name                         = "ca-${local.name}"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  tags                         = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }

  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.app.id
  }

  dynamic "secret" {
    for_each = local.app_secrets
    content {
      name                = secret.key
      key_vault_secret_id = azurerm_key_vault_secret.app[secret.value].id
      identity            = azurerm_user_assigned_identity.app.id
    }
  }

  ingress {
    external_enabled = true
    target_port      = local.app_port
    transport        = "auto"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = var.min_replicas
    max_replicas = var.max_replicas

    container {
      name   = "app"
      image  = var.container_image
      cpu    = var.container_cpu
      memory = var.container_memory

      dynamic "env" {
        for_each = local.app_env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.secret_env
        content {
          name        = env.key
          secret_name = env.value
        }
      }

      # Liveness: o processo respondeu. Reiniciar por isto é correto.
      liveness_probe {
        transport = "HTTP"
        path      = "/healthz"
        port      = local.app_port
      }

      # Readiness: banco alcançável e nenhuma capacidade bloqueante faltando.
      # Instalação sem Azure Speech NÃO derruba a réplica — ver capabilities.py.
      readiness_probe {
        transport = "HTTP"
        path      = "/readyz"
        port      = local.app_port
      }
    }
  }

  depends_on = [
    azurerm_role_assignment.app_acr_pull,
    azurerm_role_assignment.app_kv_reader,
    azurerm_role_assignment.app_openai_user,
  ]

  lifecycle {
    # A tag da imagem é atualizada pelo CI (`az containerapp update`); o Terraform
    # não deve reverter para o valor da variável no apply seguinte.
    ignore_changes = [template[0].container[0].image]
  }
}

# ------------------------------------------------------------------ CI por OIDC
# Federated credential: o GitHub Actions assume esta identidade sem nenhum segredo
# guardado no repositório.
resource "azurerm_user_assigned_identity" "ci" {
  count               = var.github_repository == "" ? 0 : 1
  name                = "id-${local.name}-ci"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "ci" {
  count               = var.github_repository == "" ? 0 : 1
  name                = "github-${var.github_branch}"
  resource_group_name = azurerm_resource_group.main.name
  parent_id           = azurerm_user_assigned_identity.ci[0].id
  audience            = ["api://AzureADTokenExchange"]
  issuer              = "https://token.actions.githubusercontent.com"
  subject             = "repo:${var.github_repository}:ref:refs/heads/${var.github_branch}"
}

resource "azurerm_role_assignment" "ci_acr_push" {
  count                = var.github_repository == "" ? 0 : 1
  scope                = azurerm_container_registry.main.id
  role_definition_name = "AcrPush"
  principal_id         = azurerm_user_assigned_identity.ci[0].principal_id
}

# Necessário para o CI atualizar a revisão do Container App.
resource "azurerm_role_assignment" "ci_app_contributor" {
  count                = var.github_repository == "" ? 0 : 1
  scope                = azurerm_resource_group.main.id
  role_definition_name = "Contributor"
  principal_id         = azurerm_user_assigned_identity.ci[0].principal_id
}
