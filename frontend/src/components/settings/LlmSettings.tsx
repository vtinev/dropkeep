import { useQuery } from '@tanstack/react-query'
import { Cpu } from 'lucide-react'
import { Badge, Input, Select, Toggle } from '@/components/ui'
import { api } from '@/lib/api'
import type { SettingsFormProps } from './settingsForm'

/** Local model provider, models and enrichment switch. */
export function LlmSettings({ form, update }: SettingsFormProps) {
  const llm = useQuery({ queryKey: ['llm'], queryFn: api.llmStatus })
  return (
    <section className="surface p-5 xl:col-span-2">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="flex items-center gap-2 font-semibold">
          <Cpu size={17} /> Local LLM
        </h2>
        <Badge tone={llm.data?.available ? 'down' : 'warn'}>
          {llm.data?.available ? `${llm.data.provider} online` : 'fallback mode'}
        </Badge>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <label className="space-y-1.5">
          <span className="text-sm font-medium">Provider</span>
          <Select
            value={form.llmProvider}
            onChange={(event) => update({ llmProvider: event.target.value as 'ollama' | 'lm_studio' })}
          >
            <option value="ollama">Ollama</option>
            <option value="lm_studio">LM Studio</option>
          </Select>
        </label>
        <div className="flex items-end justify-between rounded-lg border border-[var(--border)] px-3 py-2">
          <div>
            <p className="text-sm font-medium">Enable enrichment</p>
            <p className="text-xs faint">Matching and extraction degrade safely when offline.</p>
          </div>
          <Toggle
            checked={form.llmEnabled}
            onChange={(value) => update({ llmEnabled: value })}
            label="Enable local LLM"
          />
        </div>
        {form.llmProvider === 'lm_studio' && (
          <label className="space-y-1.5 md:col-span-2">
            <span className="text-sm font-medium">LM Studio server URL</span>
            <Input
              value={form.lmStudioUrl}
              onChange={(event) => update({ lmStudioUrl: event.target.value })}
              placeholder="http://127.0.0.1:1234"
            />
          </label>
        )}
        <label className="space-y-1.5">
          <span className="text-sm font-medium">Chat model identifier</span>
          <Input value={form.llmModel} onChange={(event) => update({ llmModel: event.target.value })} />
        </label>
        <label className="space-y-1.5">
          <span className="text-sm font-medium">Embedding model identifier</span>
          <Input value={form.embedModel} onChange={(event) => update({ embedModel: event.target.value })} />
        </label>
      </div>
      {form.llmProvider === 'lm_studio' && (
        <div className="mt-4 rounded-lg bg-[var(--bg-subtle)] p-3 text-sm muted">
          <strong className="text-[var(--text)]">Recommended:</strong> Qwen3-8B GGUF Q4_K_M for an 8 GB GPU,
          or Qwen3-14B GGUF Q4_K_M with at least 12 GB VRAM; use Nomic Embed Text v1.5 for embeddings. Load
          both in LM Studio, start the Developer server, then copy their identifiers into the fields above.
        </div>
      )}
      {llm.data?.installed_models?.length ? (
        <p className="mt-3 text-xs faint">Server models: {llm.data.installed_models.join(', ')}</p>
      ) : null}
    </section>
  )
}
