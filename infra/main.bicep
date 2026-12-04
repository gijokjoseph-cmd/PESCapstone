@description('Short prefix for resource names (lowercase letters/numbers).')
@minLength(2)
@maxLength(8)
param namePrefix string = 'eaa'

@description('Azure region for all resources.')
param location string = resourceGroup().location

@description('Deploy an Azure OpenAI account + model deployment (billed per token). Leave false to use a free-tier LLM provider (Gemini, Groq, GitHub Models).')
param deployOpenAI bool = true

@description('Region for the Azure OpenAI account only (model availability varies by region). Empty = same as location.')
param openAILocation string = 'eastus2'

@description('Azure OpenAI chat model to deploy when deployOpenAI is true.')
param openAIModelName string = 'gpt-4.1-mini'

@description('Azure OpenAI model version.')
param openAIModelVersion string = '2025-04-14'

@description('Azure OpenAI capacity in thousands of tokens per minute (keep small for a POC).')
@minValue(1)
param openAICapacity int = 30

@description('Also deploy an embeddings model for dense retrieval (negligible cost).')
param deployEmbeddings bool = true

param embeddingModelName string = 'text-embedding-3-small'

param embeddingModelVersion string = '1'

param embeddingCapacity int = 30

@description('Object ID of the user/group that should be able to read and write Key Vault secrets (az ad signed-in-user show --query id -o tsv). Optional.')
param adminObjectId string = ''

@description('Daily Log Analytics ingestion cap in GB (cost guard for the POC).')
param logDailyQuotaGb int = 1

param tags object = {
  project: 'enterprise-agent-assist'
  purpose: 'capstone-poc'
}

var suffix = uniqueString(resourceGroup().id)
var storageName = toLower(take('${namePrefix}st${suffix}', 24))
var keyVaultName = take('${namePrefix}-kv-${suffix}', 24)
var openAIName = '${namePrefix}-aoai-${take(suffix, 6)}'

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    namePrefix: namePrefix
    location: location
    dailyQuotaGb: logDailyQuotaGb
    tags: tags
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: {
    name: storageName
    location: location
    tags: tags
  }
}

module openai 'modules/openai.bicep' = if (deployOpenAI) {
  name: 'openai'
  params: {
    name: openAIName
    location: empty(openAILocation) ? location : openAILocation
    modelName: openAIModelName
    modelVersion: openAIModelVersion
    capacity: openAICapacity
    deployEmbeddings: deployEmbeddings
    embeddingModelName: embeddingModelName
    embeddingModelVersion: embeddingModelVersion
    embeddingCapacity: embeddingCapacity
    tags: tags
  }
}

module keyVault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  dependsOn: [
    openai
  ]
  params: {
    name: keyVaultName
    location: location
    adminObjectId: adminObjectId
    tags: tags
    storageAccountName: storage.outputs.name
    appInsightsName: monitoring.outputs.appInsightsName
    deployOpenAI: deployOpenAI
    openAIName: openAIName
  }
}

output storageAccountName string = storage.outputs.name
output keyVaultName string = keyVault.outputs.name
output keyVaultUri string = keyVault.outputs.uri
output logAnalyticsWorkspace string = monitoring.outputs.workspaceName
output appInsightsName string = monitoring.outputs.appInsightsName
output azureOpenAIEndpoint string = deployOpenAI ? 'https://${openAIName}.openai.azure.com/' : ''
output azureOpenAIDeployment string = deployOpenAI ? openAIModelName : ''
output azureOpenAIEmbeddingDeployment string = deployOpenAI && deployEmbeddings ? embeddingModelName : ''
output azureOpenAIAccountName string = deployOpenAI ? openAIName : ''
