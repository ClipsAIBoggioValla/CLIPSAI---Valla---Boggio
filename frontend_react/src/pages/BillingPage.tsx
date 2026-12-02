import { useEffect, useState } from 'react'
import { billingService, creditService } from '@/services/api'
import { ApiError, type BillingPlan, type CreditsPage as CreditsData, type PurchaseRead, type SubscriptionRead } from '@/types/api'
import { formatCreditBalance } from '@/components/billing/billingDisplay'

const PAGE_SIZE = 20

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  return 'No se pudo cargar el saldo de créditos.'
}

function formatDate(value: string): string {
  return new Date(value).toLocaleString('es-AR', { dateStyle: 'medium', timeStyle: 'short' })
}

function transactionLabel(type: CreditsData['transactions'][number]['transaction_type']): string {
  return { free_trial: 'Prueba gratis', usage: 'Uso', refund: 'Reembolso' }[type]
}

function amountLabel(amount: number): string {
  return `${amount > 0 ? '+' : ''}${amount}`
}

function transactionHistory(data: CreditsData) {
  if (data.transactions.length === 0) return <p>No hay movimientos todavía.</p>
  return (
    <table className="w-full text-left text-sm">
      <thead><tr><th className="py-2">Movimiento</th><th>Fecha</th><th className="text-right">Minutos</th></tr></thead>
      <tbody>{data.transactions.map((transaction) => (
        <tr key={transaction.id} className="border-t border-[var(--border-subtle)]">
          <td className="py-3">{transactionLabel(transaction.transaction_type)}</td>
          <td>{formatDate(transaction.created_at)}</td>
          <td className="text-right">{amountLabel(transaction.amount)}</td>
        </tr>
      ))}</tbody>
    </table>
  )
}

function SubscriptionPanel({ subscription, busy, onManage, onCancel }: {
  subscription: SubscriptionRead
  busy: boolean
  onManage: () => void
  onCancel: () => void
}) {
  const ends = subscription.current_period_end ? formatDate(subscription.current_period_end) : null
  return (
    <section className="card-spark">
      <h2 className="mb-2 text-lg font-bold">Tu suscripción</h2>
      <p className="text-sm text-[var(--text-secondary)]">
        Plan {subscription.plan} · {subscription.provider} · {subscription.status}
      </p>
      {ends && <p className="text-sm text-[var(--text-secondary)]">Vigente hasta {ends}</p>}
      {subscription.cancel_at_period_end && <p className="mt-1 text-sm">Se cancelará al final del período.</p>}
      <div className="mt-3 flex gap-2">
        {subscription.provider === 'stripe' && (
          <button className="btn-custom btn-custom-secondary" disabled={busy} onClick={onManage}>Gestionar</button>
        )}
        <button className="btn-custom btn-custom-secondary" disabled={busy || subscription.cancel_at_period_end} onClick={onCancel}>Cancelar</button>
      </div>
    </section>
  )
}

function paginationControls(page: number, totalPages: number, loading: boolean, setPage: (page: number) => void) {
  return (
    <div className="mt-4 flex items-center justify-between gap-3">
      <span>Página {page} de {totalPages}</span>
      <div className="flex gap-2">
        <button className="btn-custom btn-custom-secondary" disabled={page <= 1 || loading} onClick={() => setPage(page - 1)}>Anterior</button>
        <button className="btn-custom btn-custom-secondary" disabled={page >= totalPages || loading} onClick={() => setPage(page + 1)}>Siguiente</button>
      </div>
    </div>
  )
}

export default function BillingPage() {
  const [page, setPage] = useState(1)
  const [data, setData] = useState<CreditsData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [plans, setPlans] = useState<BillingPlan[]>([])
  const [purchases, setPurchases] = useState<PurchaseRead[]>([])
  const [checkoutLoading, setCheckoutLoading] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [subscription, setSubscription] = useState<SubscriptionRead | null>(null)
  const [subscriptionBusy, setSubscriptionBusy] = useState(false)

  useEffect(() => {
    let active = true
    setError(null)
    setLoading(true)
    creditService.getCredits(page, PAGE_SIZE).then((result) => {
      if (active) setData(result)
    }).catch((reason: unknown) => {
      if (active) setError(errorMessage(reason))
    }).finally(() => {
      if (active) setLoading(false)
    })
    return () => { active = false }
  }, [page])

  useEffect(() => {
    billingService.getPlans().then(setPlans).catch(() => setPlans([]))
    billingService.getPurchases().then(setPurchases).catch(() => setPurchases([]))
    billingService.getSubscription().then(setSubscription).catch(() => setSubscription(null))
  }, [])

  const manageSubscription = async () => {
    setSubscriptionBusy(true)
    setMessage(null)
    try {
      const result = await billingService.openPortal()
      const url = result.url || result.portal_url
      if (url) window.location.href = url
      else setMessage('No se recibió URL del portal.')
    } catch (reason: unknown) {
      setMessage(reason instanceof ApiError ? reason.detail : 'No se pudo abrir el portal.')
    } finally {
      setSubscriptionBusy(false)
    }
  }

  const cancelSubscription = async () => {
    setSubscriptionBusy(true)
    setMessage(null)
    try {
      await billingService.cancelSubscription()
      const updated = await billingService.getSubscription()
      setSubscription(updated)
      setMessage('Suscripción cancelada al final del período.')
    } catch (reason: unknown) {
      setMessage(reason instanceof ApiError ? reason.detail : 'No se pudo cancelar la suscripción.')
    } finally {
      setSubscriptionBusy(false)
    }
  }

  const startCheckout = async (provider: string, plan: string) => {
    setCheckoutLoading(`${provider}:${plan}`)
    setMessage(null)
    try {
      const result = await billingService.createCheckout(provider, plan)
      const url = result.url || result.checkout_url || result.payment_url
      if (url) window.location.href = url
      else setMessage('No se recibió URL de pago.')
    } catch (reason: unknown) {
      setMessage(reason instanceof ApiError ? reason.detail : 'No se pudo iniciar el pago. Reintenta.')
    } finally {
      setCheckoutLoading(null)
    }
  }

  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE))
  return (
    <main className="mx-auto max-w-4xl space-y-6">
      <header className="page-header">
        <h1 className="page-title">Billing</h1>
        <p className="page-subtitle">Consulta tu saldo, movimientos y las opciones de facturación disponibles.</p>
      </header>
      {error && <div role="alert" className="alert-custom alert-custom-danger">{error}</div>}
      {loading && <p role="status">Cargando créditos…</p>}
      {data && !loading && (
        <>
          <section className="card-spark">
            <h2 className="text-sm text-[var(--text-secondary)]">Saldo disponible</h2>
            <p className="mt-2 text-3xl font-bold text-[var(--brand-lime)]">
              {formatCreditBalance(data.balance, data.credits_unlimited)}
            </p>
          </section>
          {subscription && (
            <SubscriptionPanel
              subscription={subscription}
              busy={subscriptionBusy}
              onManage={manageSubscription}
              onCancel={cancelSubscription}
            />
          )}
          <section className="card-spark">
            <h2 className="mb-2 text-lg font-bold">Planes</h2>
            {message && <div role="alert" className="mb-4 alert-custom alert-custom-danger">{message}</div>}
            <div className="grid gap-3 md:grid-cols-3">
              {plans.map((plan) => (
                <article key={plan.id} className="rounded-xl border border-[var(--border-subtle)] p-4">
                  <h3 className="font-bold">{plan.name}</h3>
                  <p className="mt-1 text-sm text-[var(--text-secondary)]">{plan.credits} minutos</p>
                  <p className="mt-2 text-lg font-bold">{plan.price_cents === 0 ? 'Gratis' : `${(plan.price_cents / 100).toFixed(2)} ${plan.currency}`}</p>
                  <div className="mt-3 flex flex-col gap-2">
                    <button className="btn-custom btn-custom-primary" disabled={checkoutLoading !== null || plan.price_cents === 0} onClick={() => startCheckout('stripe', plan.id)}>
                      {checkoutLoading === `stripe:${plan.id}` ? 'Redirigiendo…' : 'Pagar con Stripe'}
                    </button>
                    <button className="btn-custom btn-custom-secondary" disabled={checkoutLoading !== null || plan.price_cents === 0} onClick={() => startCheckout('mercadopago', plan.id)}>
                      {checkoutLoading === `mercadopago:${plan.id}` ? 'Redirigiendo…' : 'Pagar con MercadoPago'}
                    </button>
                  </div>
                </article>
              ))}
            </div>
            {purchases.length > 0 && (
              <div className="mt-6">
                <h3 className="mb-3 text-lg font-bold">Compras</h3>
                <table className="w-full text-left text-sm">
                  <thead><tr><th className="py-2">Plan</th><th>Proveedor</th><th>Estado</th><th className="text-right">Minutos</th></tr></thead>
                  <tbody>{purchases.map((purchase) => (
                    <tr key={purchase.id} className="border-t border-[var(--border-subtle)]">
                      <td className="py-3">{purchase.plan}</td>
                      <td>{purchase.provider}</td>
                      <td>{purchase.status}</td>
                      <td className="text-right">+{purchase.credits}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </section>
          <section className="card-spark overflow-x-auto">
            <h2 className="mb-4 text-lg font-bold">Historial</h2>
            {transactionHistory(data)}
            <p className="mt-3 text-xs text-[var(--text-secondary)]">{data.total} movimientos</p>
            {paginationControls(page, totalPages, loading, setPage)}
          </section>
        </>
      )}
    </main>
  )
}
