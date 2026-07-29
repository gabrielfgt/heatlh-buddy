# Deploy no Azure — East US 2

Runbook do `infra/terraform/`. O Terraform foi validado (`init`, `validate`, `fmt`);
`plan` e `apply` exigem credencial e são executados por você.

> **Região.** Tudo em **East US 2**, escolhido pelo catálogo de modelos e pela quota de
> Azure OpenAI. Isso faz dado clínico sair do Brasil — decisão consciente, registrada em
> [`relatorio_tecnico.md`](relatorio_tecnico.md). Para residência brasileira, troque
> `location` e reveja `openai_chat_model_version`: a disponibilidade de modelo varia por
> região e Brazil South tem catálogo menor.

## 0. Pré-requisitos

| Item | Por quê |
|---|---|
| `az login` na subscription certa | O provider herda a credencial do CLI |
| **`Contributor` + `User Access Administrator`** no escopo | Contributor **não** cria role assignment, e o deploy precisa de três (`Cognitive Services OpenAI User`, `Key Vault Secrets User`, `AcrPull`). `Owner` cobre os dois |
| Quota de TPM de Azure OpenAI em East US 2 | É o item que mais reprova deploy |
| `terraform >= 1.6` | Versão mínima declarada |

Confira a quota **antes** — a conta de Cognitive Services cria normalmente e é o
*deployment do modelo* que falha:

```bash
az cognitiveservices usage list -l eastus2 -o table | grep -i openai
```

Se `OpenAI.GlobalStandard.gpt-4.1` estiver em zero, peça aumento de quota no portal ou
reduza `openai_chat_capacity`.

Confirme também a versão do modelo na região:

```bash
az cognitiveservices model list -l eastus2 \
  --query "[?model.name=='gpt-4.1'].model.version" -o tsv
```

## 1. Provisionar a base (sem o app)

O ACR nasce vazio, então o Container App não pode subir no primeiro apply — daí
`deploy_app = false`.

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # edite subscription_id
terraform init
terraform plan -out=tfplan
terraform apply tfplan
```

Cria: resource group, Log Analytics, ACR, identidade gerenciada, **Azure OpenAI** (com
deployments de chat e embedding), **Speech**, **Language (TA4H)**, **Key Vault** com os
segredos, **PostgreSQL Flexible** e o Container Apps Environment.

## 2. Construir a imagem

```bash
ACR=$(terraform output -raw acr_name)

# `media` analisa vídeo real (MediaPipe + OpenCV + YOLOv8, ~1,4 GB).
az acr build --registry "$ACR" --image health-buddy:media-v1 --target media --file ../../Dockerfile ../..

# `app` é menor e RECUSA upload de vídeo com instrução (nunca troca por dado sintético).
# az acr build --registry "$ACR" --image health-buddy:app-v1 --target app --file ../../Dockerfile ../..
```

O alvo `media` embute `yolov8n.pt` em `/opt/models`. É de propósito: baixar peso em
runtime não funciona em container sem saída para a internet, e a falha só apareceria na
primeira análise de vídeo.

## 3. Subir o app

```bash
terraform apply \
  -var deploy_app=true \
  -var "container_image=$(terraform output -raw acr_login_server)/health-buddy:media-v1"

terraform output app_url
terraform output -raw demo_password   # login: medico@hospital.local
```

## 4. Verificar

```bash
URL=$(terraform output -raw app_url)
curl -s "$URL/healthz"          # processo vivo
curl -s "$URL/readyz" | jq      # banco + capacidades — o que importa
```

E o inventário completo dentro do container:

```bash
az containerapp exec -n "$(terraform output -raw app_name)" \
  -g "$(terraform output -raw resource_group)" \
  --command "python -m health_buddy.cli doctor"
```

O que esperar de um deploy correto:

```
✅ Persistência (Postgres)          estado compartilhado entre réplicas
✅ LLM (Azure OpenAI)               auth por Managed Identity
✅ Transcrição (Azure AI Speech)    pt-BR com diarização
✅ NLP clínico (TA4H)               atenção: pt é PREVIEW no serviço
✅ Análise de vídeo (pose real)     só no alvo `media`
❌ Alerta para a equipe médica      se você não definiu alert_webhook_url
```

O último item é o que costuma passar batido: **sem destino de alerta, o sistema detecta,
audita, mostra na tela e não avisa ninguém.** `doctor` sai com código 1 nesse caso, de
propósito. Para resolver:

```bash
terraform apply -var deploy_app=true \
  -var "container_image=..." \
  -var "alert_webhook_url=https://<tenant>.webhook.office.com/webhookb2/..."
```

Confirme a entrega na aba **Fusão** de um paciente em banda amarela/vermelha: a tela
mostra `✅ notificação entregue via webhook` ou a falha com o erro. A trilha completa
está na tabela `alert_deliveries`.

## 5. CI/CD por OIDC (opcional)

```bash
terraform apply -var deploy_app=true -var "container_image=..." \
  -var "github_repository=sua-org/health-buddy"
```

Depois configure em **Settings → Actions → Variables**:

| Variable | Valor |
|---|---|
| `AZURE_CLIENT_ID` | `terraform output -raw ci_client_id` |
| `AZURE_TENANT_ID` | `terraform output -raw tenant_id` |
| `AZURE_SUBSCRIPTION_ID` | sua subscription |
| `ACR_NAME` | `terraform output -raw acr_name` |
| `RESOURCE_GROUP` | `terraform output -raw resource_group` |
| `CONTAINER_APP` | `terraform output -raw app_name` |
| `IMAGE_TARGET` | `media` ou `app` |

Nenhum segredo é armazenado: `.github/workflows/deploy.yml` troca o token OIDC do
GitHub pela identidade federada. O workflow roda `ruff` e `pytest` **antes** do build —
a suíte fixa a invariante de integridade, então falha ali é bloqueio de deploy.

## 6. Rollback

`revision_mode = "Single"` mantém as revisões anteriores desativadas, prontas para voltar:

```bash
APP=$(terraform output -raw app_name); RG=$(terraform output -raw resource_group)
az containerapp revision list -n "$APP" -g "$RG" -o table
az containerapp revision activate -n "$APP" -g "$RG" --revision <revisao-anterior>
```

## 7. Custo

Ordem de grandeza em repouso, com os defaults (`B_Standard_B1ms`, 1 réplica, ACR Basic,
três Cognitive Services S0, Log Analytics). Os S0 de OpenAI/Speech/Language **não têm
custo fixo relevante** — cobram por uso (token, hora de áudio, registro de texto). O
custo fixo vem do Postgres, do Container App com `min_replicas=1` e do ACR.

Para conferir com preço real da sua região e moeda:

```bash
az vm list-skus -l eastus2 --query "[?name=='Standard_B1ms']" -o table   # referência de porte
# Preço oficial: https://azure.microsoft.com/pricing/calculator/
```

Reduções óbvias: `min_replicas=0` (aceitando cold start), alvo `app` em vez de `media`,
e `openai_chat_capacity` menor.

## 8. Destruir

```bash
terraform destroy
```

Duas travas deliberadas: `prevent_destroy` no banco `healthbuddy` (derrubar base clínica
por um rename de arquivo não é aceitável) e `purge_soft_delete_on_destroy = false` no Key
Vault — os segredos ficam recuperáveis por 30 dias. Para destruir mesmo, remova o
`prevent_destroy` de `data.tf` conscientemente.

## Pendências conhecidas desta infraestrutura

Estão na fase 3 do plano, não são esquecimento:

- **State local.** `terraform.tfstate` carrega a senha do Postgres em texto claro e está
  no `.gitignore`. Uso compartilhado exige backend remoto (Storage Account + lock).
- **Postgres com acesso público** liberado para "serviços do Azure"
  (`0.0.0.0`, a convenção do Azure — não é a internet inteira). O endurecimento é VNet
  integrada + Private Endpoint.
- **Vídeo roda dentro do request.** Um vídeo longo pode estourar o timeout do ingress. A
  correção é fila (Container Apps Job com KEDA), não aumentar o timeout.
- **Sem App Insights/OpenTelemetry** — só Log Analytics via Container Apps.
- **Sem RBAC por paciente**: qualquer usuário autenticado vê e exclui qualquer paciente.
- **Abuse monitoring do Azure OpenAI** não está com opt-out. Para dado de saúde, solicite
  a isenção de retenção de prompt à Microsoft.
