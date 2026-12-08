import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bot } from 'lucide-react'
import { Badge, Button, Input, useToast } from '@/components/ui'
import { api } from '@/lib/api'

/** Telegram bot token and private-chat pairing. */
export function TelegramSettings() {
  const client = useQueryClient()
  const toast = useToast()
  const [telegramToken, setTelegramToken] = useState('')
  const [pairing, setPairing] = useState<{ instructions: string; deep_link: string | null } | null>(null)
  const telegram = useQuery({ queryKey: ['telegram'], queryFn: api.telegramStatus })
  const configureTelegram = useMutation({
    mutationFn: () => api.telegramConfigure(telegramToken),
    onSuccess: (data) => {
      setTelegramToken('')
      setPairing(null)
      client.invalidateQueries({ queryKey: ['telegram'] })
      toast(`Connected to @${data.bot_username ?? 'Telegram bot'}`)
    },
    onError: (error) => toast(error instanceof Error ? error.message : 'Could not save Telegram token'),
  })
  const pair = useMutation({
    mutationFn: api.telegramPair,
    onSuccess: (data) => setPairing(data),
    onError: (error) => toast(error instanceof Error ? error.message : 'Could not create pairing code'),
  })
  const testTelegram = useMutation({
    mutationFn: api.telegramTest,
    onSuccess: (data) => toast(data.sent ? 'Test message sent' : 'Telegram is not paired yet'),
    onError: (error) => toast(error.message, 'error'),
  })
  return (
    <section className="p-5">
      <div className="mb-1 flex items-center justify-between">
        <h3 className="flex items-center gap-2 text-base font-medium">
          <Bot size={17} /> Telegram
        </h3>
        <Badge tone={telegram.data?.paired ? 'down' : telegram.data?.configured ? 'warn' : 'neutral'}>
          {telegram.data?.paired ? 'paired' : telegram.data?.configured ? 'token saved' : 'not configured'}
        </Badge>
      </div>
      <p className="mb-4 text-sm muted">
        Create a bot with @BotFather, paste its token here, then pair your private chat.
      </p>
      <label className="mb-3 block space-y-1.5">
        <span className="text-sm font-medium">Bot token</span>
        <div className="flex gap-2">
          <Input
            type="password"
            value={telegramToken}
            onChange={(event) => setTelegramToken(event.target.value)}
            placeholder={telegram.data?.configured ? 'Token stored - paste to replace' : '123456789:AA…'}
          />
          <Button
            loading={configureTelegram.isPending}
            disabled={!telegramToken.trim()}
            onClick={() => configureTelegram.mutate()}
          >
            Save token
          </Button>
        </div>
      </label>
      {telegram.data?.bot_username && (
        <p className="mb-3 text-xs faint">Bot: @{telegram.data.bot_username}</p>
      )}
      {pairing ? (
        <div className="rounded-lg bg-[var(--bg-subtle)] p-3 text-sm">
          <code>{pairing.instructions}</code>
          {pairing.deep_link && (
            <Button
              className="mt-3 w-full"
              variant="primary"
              onClick={() => window.open(pairing.deep_link!, '_blank', 'noopener,noreferrer')}
            >
              Open bot and pair
            </Button>
          )}
        </div>
      ) : (
        <div className="flex gap-2">
          <Button
            loading={pair.isPending}
            disabled={!telegram.data?.configured || telegram.data?.paired}
            onClick={() => pair.mutate()}
          >
            {telegram.data?.paired ? 'Paired' : 'Create pairing code'}
          </Button>
          {telegram.data?.paired && (
            <Button loading={testTelegram.isPending} onClick={() => testTelegram.mutate()}>
              Send test
            </Button>
          )}
        </div>
      )}
    </section>
  )
}
