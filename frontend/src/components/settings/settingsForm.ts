/** Settings edited on the Settings page and saved together with one button. */
export type SettingsForm = {
  digestHour: string
  digestMinute: string
  quietStart: string
  quietEnd: string
  dropThreshold: string
  llmEnabled: boolean
  llmProvider: 'ollama' | 'lm_studio'
  lmStudioUrl: string
  llmModel: string
  embedModel: string
}

export type SettingsFormProps = {
  form: SettingsForm
  update: (fields: Partial<SettingsForm>) => void
}
