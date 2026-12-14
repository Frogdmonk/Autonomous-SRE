"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  CreditCard,
  Flame,
  Loader2,
  Mail,
  MessageSquare,
  Minus,
  Package,
  Plus,
  RotateCcw,
  Search,
  ShoppingCart,
  Star,
  Tag,
  Truck,
  Warehouse,
  Webhook,
} from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/providers";
import { Button, MetricStrip, PageHeader, SegmentedControl } from "@/components/ui";
import type { StoreProduct } from "@/lib/types";

function money(cents: number | undefined | null): string {
  if (cents === undefined || cents === null) return "$0.00";
  return `$${(cents / 100).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export default function LiveStorePage() {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("All");
  const [cart, setCart] = useState<Array<{ product: StoreProduct; quantity: number }>>([]);
  const [customerId, setCustomerId] = useState("cust_001");
  const [region, setRegion] = useState("US");
  const [paymentMethod, setPaymentMethod] = useState("visa_4242");
  const [promoCode, setPromoCode] = useState("");
  const [selectedCarrierIdx, setSelectedCarrierIdx] = useState(0);
  const [opsTab, setOpsTab] = useState<"orders" | "shipments" | "notifications">("orders");
  const [orderNotice, setOrderNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const overviewQ = useQuery({
    queryKey: ["store-overview"],
    queryFn: api.getStoreOverview,
    refetchInterval: 3000,
  });

  const catalogQ = useQuery({
    queryKey: ["store-catalog", search, category],
    queryFn: () => api.getStoreCatalog({ q: search, category, limit: 60 }),
    refetchInterval: 6000,
  });

  const trendingQ = useQuery({
    queryKey: ["store-trending"],
    queryFn: () => api.getStoreTrending(6),
    refetchInterval: 10000,
  });

  const customersQ = useQuery({
    queryKey: ["store-customers"],
    queryFn: api.getStoreCustomers,
  });

  const promosQ = useQuery({
    queryKey: ["store-promos"],
    queryFn: api.getStorePromos,
  });

  const shipmentsQ = useQuery({
    queryKey: ["store-shipments"],
    queryFn: () => api.getStoreShipments(25),
    refetchInterval: 4000,
  });

  const notificationsQ = useQuery({
    queryKey: ["store-notifications"],
    queryFn: () => api.getStoreNotifications(25),
    refetchInterval: 4000,
  });

  const cartSubtotal = useMemo(
    () => cart.reduce((acc, item) => acc + item.product.price_cents * item.quantity, 0),
    [cart],
  );

  const cartWeightKg = useMemo(() => {
    const grams = cart.reduce(
      (acc, item) => acc + (item.product.weight_grams || 350) * item.quantity,
      0,
    );
    return Number(Math.max(0.5, grams / 1000).toFixed(2));
  }, [cart]);

  const ratesQ = useQuery({
    queryKey: ["store-shipping-rates", region, cartWeightKg, cartSubtotal],
    queryFn: () =>
      api.quoteShippingRates({
        region,
        weight_kg: cartWeightKg,
        subtotal_cents: cartSubtotal || 5000,
      }),
    refetchInterval: 15000,
  });

  const quotes = ratesQ.data?.quotes ?? [];
  const activeQuote = quotes[selectedCarrierIdx] ?? quotes[0];

  const checkoutMut = useMutation({
    mutationFn: () =>
      api.placeStoreOrder({
        items: cart.map((c) => ({ sku: c.product.sku, quantity: c.quantity })),
        customer_id: customerId,
        region,
        payment_method: paymentMethod,
        promo_code: promoCode || undefined,
        carrier: activeQuote?.carrier,
        service_level: activeQuote?.service_level,
        shipping_fee_override_cents: activeQuote?.rate_cents,
      }),
    onSuccess: (res) => {
      const ord = res.order;
      setCart([]);
      pushToast({
        tone: "success",
        title: `Order ${ord.order_id} confirmed`,
        description: `${money(ord.total_cents)} via ${ord.gateway} · ${ord.carrier ?? "Carrier"} ${ord.tracking_number}`,
      });
      setOrderNotice({
        kind: "ok",
        text: `Order ${ord.order_id} confirmed (${money(ord.total_cents)} via ${ord.gateway}) · ${ord.carrier ?? "Carrier"} ${ord.tracking_number} · Email dispatched`,
      });
      void queryClient.invalidateQueries({ queryKey: ["store-overview"] });
      void queryClient.invalidateQueries({ queryKey: ["store-catalog"] });
      void queryClient.invalidateQueries({ queryKey: ["store-shipments"] });
      void queryClient.invalidateQueries({ queryKey: ["store-notifications"] });
    },
    onError: (err: Error) => {
      pushToast({
        tone: "error",
        title: "Checkout failed (Saga compensated)",
        description: err.message,
      });
      setOrderNotice({
        kind: "err",
        text: `Checkout failed (Saga rolled back inventory): ${err.message}`,
      });
    },
  });

  const refundMut = useMutation({
    mutationFn: api.refundStoreOrder,
    onSuccess: (res) => {
      pushToast({
        tone: "info",
        title: `Order ${res.order.order_id} refunded`,
        description: `Stock released to ${res.order.warehouse} & confirmation email queued.`,
      });
      setOrderNotice({
        kind: "ok",
        text: `Order ${res.order.order_id} refunded, stock released to ${res.order.warehouse}, and refund email queued.`,
      });
      void queryClient.invalidateQueries({ queryKey: ["store-overview"] });
      void queryClient.invalidateQueries({ queryKey: ["store-catalog"] });
      void queryClient.invalidateQueries({ queryKey: ["store-notifications"] });
    },
    onError: (err: Error) => setOrderNotice({ kind: "err", text: err.message }),
  });

  const addToCart = (product: StoreProduct) => {
    setCart((prev) => {
      const idx = prev.findIndex((i) => i.product.sku === product.sku);
      if (idx >= 0) {
        const next = [...prev];
        next[idx] = { ...next[idx], quantity: next[idx].quantity + 1 };
        return next;
      }
      return [...prev, { product, quantity: 1 }];
    });
  };

  const updateQty = (sku: string, delta: number) => {
    setCart((prev) =>
      prev
        .map((i) => (i.product.sku === sku ? { ...i, quantity: i.quantity + delta } : i))
        .filter((i) => i.quantity > 0),
    );
  };

  const ov = overviewQ.data;
  const products = catalogQ.data?.items ?? [];
  const categories = [
    "All",
    ...(catalogQ.data?.categories ?? [
      "Electronics",
      "Apparel",
      "Home & Kitchen",
      "Fitness & Outdoor",
      "Beauty & Care",
      "Books & Desk",
    ]),
  ];

  return (
    <div className="space-y-6">
      {/* Apple Carbon Storefront Header */}
      <PageHeader
        title="Storefront & Fulfillment"
        description="Live 60-SKU catalog backed by catalog-search, cart, inventory, payments, shipping, and notifications microservices."
      />

      {/* Unified KPI Strip */}
      <MetricStrip
        items={[
          {
            label: "Live GMV",
            value: money(ov?.payments?.gmv_cents),
            detail: `Avg ${money(ov?.payments?.avg_order_cents)}`,
          },
          {
            label: "Orders Saga",
            value: ov?.orders_total ?? 0,
            detail: `${ov?.orders_confirmed ?? 0} ok · ${ov?.orders_refunded ?? 0} refunded`,
          },
          {
            label: "Search Queries",
            value: (ov?.search?.total_queries ?? 0).toLocaleString(),
            detail: `${ov?.search?.cache_hit_rate_pct ?? 94}% cache hit`,
          },
          {
            label: "Inventory Pool",
            value: (ov?.inventory?.total_units ?? 0).toLocaleString(),
            detail: `${ov?.inventory?.low_stock_skus ?? 0} low stock`,
          },
          {
            label: "Shipments",
            value: ov?.shipping?.total_shipments ?? 0,
            detail: `${ov?.shipping?.on_time_rate_pct ?? 98.4}% on-time`,
          },
          {
            label: "Notifications",
            value: ov?.notifications?.total_sent ?? 0,
            detail: `${ov?.notifications?.delivery_rate_pct ?? 100}% delivered`,
          },
        ]}
      />

      {/* Trending Strip from catalog-search-service */}
      {(trendingQ.data?.items?.length ?? 0) > 0 && (
        <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2 text-xs font-medium text-[#E5E5EA]">
              <Flame className="h-3.5 w-3.5 text-[#8E8E93]" />
              Trending Catalog
            </div>
            <span className="text-[11px] text-[#63636A]">Ranked by views &amp; rating</span>
          </div>
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
            {(trendingQ.data?.items ?? []).map((p) => (
              <button
                key={p.sku}
                type="button"
                onClick={() => addToCart(p)}
                className="group rounded-[10px] border border-white/[0.07] bg-[#0A0A0C] p-2.5 text-left transition hover:border-white/[0.16]"
              >
                <div className="flex items-center justify-between text-[10px]">
                  <span className="font-mono-code text-[#8E8E93]">{p.sku}</span>
                  <span className="inline-flex items-center gap-0.5 text-[#98989F]">
                    <Star className="h-2.5 w-2.5 fill-[#98989F]" />
                    {p.rating}
                  </span>
                </div>
                <div className="mt-1 truncate text-xs font-medium text-[#F5F5F7]">{p.name}</div>
                <div className="mt-1.5 flex items-center justify-between font-mono-code text-[11px]">
                  <span className="font-semibold text-[#D1D1D6]">{money(p.price_cents)}</span>
                  <span className="text-[10px] text-[#8E8E93] group-hover:text-white">+ Add</span>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {orderNotice && (
        <div
          className={`flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-xs ${
            orderNotice.kind === "err"
              ? "border-[#FF453A]/40 bg-[#FF453A]/10 text-[#FF6961]"
              : "border-[#30D158]/40 bg-[#30D158]/10 text-[#5CE17E]"
          }`}
        >
          <span className="flex items-center gap-2">
            {orderNotice.kind === "err" ? (
              <AlertTriangle className="h-4 w-4 shrink-0" />
            ) : (
              <CheckCircle2 className="h-4 w-4 shrink-0" />
            )}
            {orderNotice.text}
          </span>
          <button
            type="button"
            onClick={() => setOrderNotice(null)}
            className="text-zinc-400 hover:text-white"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Main Split: 60-Product Catalog + Live Checkout Drawer */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[1.6fr_1fr]">
        {/* Left: Product Catalog */}
        <div className="space-y-4 rounded-[14px] border border-white/[0.08] bg-[#111114] p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="pointer-events-none absolute top-1/2 left-3.5 h-3.5 w-3.5 -translate-y-1/2 text-zinc-500" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search 60 products via catalog-search-service (SKU, name, brand, tag)…"
                className="w-full rounded-xl border border-white/[0.1] bg-black/45 py-2 pr-3 pl-9 text-xs text-white placeholder-zinc-500 focus:border-[#0A84FF] focus:outline-none"
              />
            </div>
            <span className="font-mono-code text-xs text-zinc-400">
              {catalogQ.data?.total ?? 0} SKUs
            </span>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {categories.map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setCategory(cat)}
                className={`rounded-full px-3 py-1 text-[11.5px] font-medium transition ${
                  category === cat
                    ? "bg-[#F5F5F7] text-[#09090B]"
                    : "border border-white/[0.08] bg-[#0A0A0C] text-[#98989F] hover:text-white"
                }`}
              >
                {cat}
              </button>
            ))}
          </div>

          <div className="grid max-h-[540px] grid-cols-1 gap-3 overflow-y-auto pr-1 sm:grid-cols-2">
            {catalogQ.isLoading ? (
              <div className="col-span-2 py-12 text-center text-xs text-zinc-500">
                Loading live catalog from catalog-search-service…
              </div>
            ) : (
              products.map((p) => {
                const avail =
                  p.available ??
                  Object.values(p.warehouses ?? {}).reduce((a, b) => a + Number(b), 0);
                const isLow = p.low_stock ?? avail <= (p.reorder_point ?? 25);
                return (
                  <div
                    key={p.sku}
                    className="flex flex-col justify-between rounded-[11px] border border-white/[0.07] bg-[#0A0A0C] p-3.5 transition hover:border-white/[0.15]"
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono-code text-[10.5px] text-[#8E8E93]">{p.sku}</span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                            isLow
                              ? "bg-[#FF9F0A]/15 text-[#FFB340]"
                              : "bg-white/[0.06] text-[#98989F]"
                          }`}
                        >
                          {avail} in stock
                        </span>
                      </div>
                      <h3 className="mt-1 text-[13px] font-semibold text-[#F5F5F7]">{p.name}</h3>
                      <div className="mt-0.5 flex items-center gap-2 text-[11px] text-[#63636A]">
                        <span>{p.brand}</span>
                        <span>·</span>
                        <span>{p.category}</span>
                        <span>·</span>
                        <span className="inline-flex items-center gap-0.5 text-[#98989F]">
                          <Star className="h-3 w-3 fill-[#98989F]" />
                          {p.rating}
                        </span>
                      </div>
                    </div>

                    <div className="mt-3 flex items-center justify-between gap-2 border-t border-white/[0.06] pt-2.5">
                      <div className="font-mono-code">
                        <span className="text-sm font-semibold text-[#F5F5F7] tabular-nums">
                          {money(p.price_cents)}
                        </span>
                        {p.compare_at_cents && (
                          <span className="ml-1.5 text-[11px] text-[#63636A] line-through">
                            {money(p.compare_at_cents)}
                          </span>
                        )}
                      </div>
                      <Button variant="secondary" size="sm" onClick={() => addToCart(p)}>
                        <Plus className="h-3 w-3" />
                        Add
                      </Button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Right: Live Checkout Cart + Carrier Quotes + Warehouse & Gateway Stats */}
        <div className="space-y-4">
          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <ShoppingCart className="h-4 w-4 text-[#8E8E93]" />
                <h2 className="text-[14px] font-semibold text-[#F5F5F7]">Checkout Saga</h2>
              </div>
              <span className="font-mono-code text-xs text-[#63636A]">
                {cart.length} line(s) · {cartWeightKg}kg
              </span>
            </div>

            {cart.length === 0 ? (
              <div className="mt-4 rounded-2xl border border-dashed border-white/[0.08] py-5 text-center text-xs text-zinc-500">
                Add products to run a live checkout across cart → inventory → payments → shipping → notifications.
              </div>
            ) : (
              <div className="mt-3 space-y-2">
                {cart.map((item) => (
                  <div
                    key={item.product.sku}
                    className="flex items-center justify-between gap-2 rounded-xl bg-black/35 px-3 py-2 text-xs"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-white">{item.product.name}</div>
                      <div className="font-mono-code text-[10.5px] text-zinc-400">
                        {money(item.product.price_cents)} × {item.quantity}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => updateQty(item.product.sku, -1)}
                        className="rounded-lg bg-white/[0.08] p-1 text-white hover:bg-white/[0.15]"
                      >
                        <Minus className="h-3 w-3" />
                      </button>
                      <span className="w-5 text-center font-mono-code text-white">
                        {item.quantity}
                      </span>
                      <button
                        type="button"
                        onClick={() => updateQty(item.product.sku, 1)}
                        className="rounded-lg bg-white/[0.08] p-1 text-white hover:bg-white/[0.15]"
                      >
                        <Plus className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <div className="mt-4 grid grid-cols-2 gap-2.5 text-xs">
              <label className="text-zinc-400">
                Customer
                <select
                  value={customerId}
                  onChange={(e) => setCustomerId(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/50 px-2.5 py-2 text-xs text-white"
                >
                  {(customersQ.data?.customers ?? []).map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} ({c.tier})
                    </option>
                  ))}
                </select>
              </label>

              <label className="text-zinc-400">
                Shipping Region
                <select
                  value={region}
                  onChange={(e) => {
                    setRegion(e.target.value);
                    setSelectedCarrierIdx(0);
                  }}
                  className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/50 px-2.5 py-2 text-xs text-white"
                >
                  <option value="US">US (us-east-1)</option>
                  <option value="US-WEST">US West (us-west-2)</option>
                  <option value="EU">EU (eu-central-1)</option>
                  <option value="UK">UK (eu-central-1)</option>
                  <option value="IN">IN (ap-south-1)</option>
                </select>
              </label>

              <label className="text-zinc-400">
                Payment Method
                <select
                  value={paymentMethod}
                  onChange={(e) => setPaymentMethod(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/50 px-2.5 py-2 text-xs text-white"
                >
                  <option value="visa_4242">Visa •••• 4242</option>
                  <option value="mc_5555">Mastercard •••• 5555</option>
                  <option value="amex_3782">Amex •••• 3782</option>
                  <option value="upi_icici">UPI (Razorpay)</option>
                  <option value="apple_pay">Apple Pay</option>
                </select>
              </label>

              <label className="text-zinc-400">
                Promo Code (<span className="font-mono-code">cart-service</span>)
                <select
                  value={promoCode}
                  onChange={(e) => setPromoCode(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/50 px-2.5 py-2 text-xs text-white"
                >
                  <option value="">None</option>
                  {(promosQ.data?.promos ?? [])
                    .filter((p) => p.active)
                    .map((p) => (
                      <option key={p.code} value={p.code}>
                        {p.code} ({p.type === "percent" ? `${p.value}% off` : "Free Ship"})
                      </option>
                    ))}
                </select>
              </label>
            </div>

            {/* Live Carrier Rate Quotes from shipping-service */}
            {quotes.length > 0 && (
              <div className="mt-3.5">
                <div className="mb-1.5 flex items-center justify-between text-[11px] text-zinc-400">
                  <span className="inline-flex items-center gap-1">
                    <Truck className="h-3 w-3 text-[#FFD60A]" />
                    Live Carrier Rates (<span className="font-mono-code">shipping-service</span>)
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  {quotes.slice(0, 4).map((q, idx) => {
                    const active = idx === selectedCarrierIdx;
                    return (
                      <button
                        key={`${q.carrier}-${q.service_level}`}
                        type="button"
                        onClick={() => setSelectedCarrierIdx(idx)}
                        className={`rounded-xl border px-2.5 py-2 text-left text-[11px] transition ${
                          active
                            ? "border-[#0A84FF] bg-[#0A84FF]/15 text-white"
                            : "border-white/[0.08] bg-black/35 text-zinc-300 hover:bg-white/[0.05]"
                        }`}
                      >
                        <div className="flex items-center justify-between font-semibold">
                          <span>{q.carrier}</span>
                          <span className="font-mono-code text-[#5CE17E]">
                            {q.rate_cents === 0 ? "FREE" : money(q.rate_cents)}
                          </span>
                        </div>
                        <div className="mt-0.5 text-[10px] text-zinc-400">
                          {q.service_level} · {q.eta_days}d ETA
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="mt-4 flex items-center justify-between border-t border-white/[0.08] pt-3">
              <div>
                <div className="text-[11px] text-[#8E8E93]">
                  Subtotal + {activeQuote ? `${activeQuote.carrier} shipping` : "shipping"}
                </div>
                <div className="font-mono-code text-lg font-semibold text-[#F5F5F7] tabular-nums">
                  {money(cartSubtotal + (activeQuote?.rate_cents ?? 0))}
                </div>
              </div>
              <Button
                variant="primary"
                size="md"
                disabled={cart.length === 0 || checkoutMut.isPending}
                onClick={() => checkoutMut.mutate()}
              >
                {checkoutMut.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <CreditCard className="h-3.5 w-3.5" />
                )}
                Place Live Order
              </Button>
            </div>
          </div>

          {/* 4-Warehouse Fulfillment + Gateway Breakdown */}
          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-4">
            <div>
              <div className="flex items-center gap-2 text-xs font-semibold text-[#F5F5F7]">
                <Warehouse className="h-3.5 w-3.5 text-[#8E8E93]" />
                Regional Warehouses
              </div>
              <div className="mt-2.5 grid grid-cols-2 gap-2 font-mono-code text-xs tabular-nums">
                {(ov?.inventory?.warehouses ?? []).map((w) => (
                  <div key={w.warehouse} className="rounded-[9px] border border-white/[0.06] bg-[#0A0A0C] px-3 py-2">
                    <div className="text-[10.5px] text-[#8E8E93]">{w.warehouse}</div>
                    <div className="mt-0.5 font-semibold text-[#F5F5F7]">
                      {w.total_units.toLocaleString()} units
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div>
              <div className="flex items-center gap-2 text-xs font-semibold text-[#F5F5F7]">
                <Tag className="h-3.5 w-3.5 text-[#8E8E93]" />
                Payment Gateways
              </div>
              <div className="mt-2 space-y-1.5 font-mono-code text-xs tabular-nums">
                {(ov?.payments?.gateways ?? []).map((g) => (
                  <div
                    key={g.gateway}
                    className="flex items-center justify-between rounded-[9px] border border-white/[0.06] bg-[#0A0A0C] px-3 py-1.5"
                  >
                    <span className="text-[#D1D1D6]">{g.gateway}</span>
                    <span className="text-[#8E8E93]">
                      {g.count} tx · <strong className="text-[#F5F5F7]">{money(g.gmv_cents)}</strong>
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Live Multi-Service Operations Ledger (Orders / Shipments / Notifications) */}
      <section className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <SegmentedControl
            value={opsTab}
            onChange={(next) => setOpsTab(next)}
            options={[
              { id: "orders", label: "Orders", badge: ov?.orders_total ?? 0 },
              { id: "shipments", label: "Shipments", badge: shipmentsQ.data?.total ?? 0 },
              { id: "notifications", label: "Notifications", badge: notificationsQ.data?.total ?? 0 },
            ]}
          />
          <span className="text-xs text-[#63636A]">Auto-refreshing every 3s</span>
        </div>

        {opsTab === "orders" && (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-white/[0.08] text-[10.5px] uppercase tracking-wider text-zinc-500">
                  <th className="py-2 pr-3">Order</th>
                  <th className="py-2 pr-3">Customer</th>
                  <th className="py-2 pr-3">Items</th>
                  <th className="py-2 pr-3">Fulfillment / Carrier</th>
                  <th className="py-2 pr-3">Gateway / Fraud</th>
                  <th className="py-2 pr-3">Total</th>
                  <th className="py-2">Status / Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                {(ov?.recent_orders ?? []).map((o) => (
                  <tr key={o.order_id} className="hover:bg-white/[0.02]">
                    <td className="py-2.5 pr-3 font-mono-code font-semibold text-[#64D2FF]">
                      {o.order_id}
                    </td>
                    <td className="py-2.5 pr-3">
                      <div className="font-medium text-white">{o.customer_name}</div>
                      <div className="text-[10.5px] uppercase text-zinc-500">
                        {o.customer_tier} · {o.region}
                      </div>
                    </td>
                    <td className="py-2.5 pr-3 text-zinc-300">
                      {o.items.map((it) => `${it.quantity}× ${it.name}`).join(", ")}
                    </td>
                    <td className="py-2.5 pr-3 font-mono-code text-[11px] text-zinc-300">
                      <div>
                        {o.warehouse} {o.carrier ? `· ${o.carrier}` : ""}
                      </div>
                      <div className="inline-flex items-center gap-1 text-[10px] text-zinc-500">
                        <Truck className="h-3 w-3" /> {o.tracking_number}
                      </div>
                    </td>
                    <td className="py-2.5 pr-3 font-mono-code text-[11px]">
                      <div className="text-zinc-200">{o.gateway}</div>
                      <div className="text-[10px] text-zinc-500">risk {o.fraud_score}/100</div>
                    </td>
                    <td className="py-2.5 pr-3 font-mono-code font-semibold text-white tabular-nums">
                      {money(o.total_cents)}
                      {o.applied_promo && (
                        <div className="text-[10px] text-[#5CE17E]">{o.applied_promo}</div>
                      )}
                    </td>
                    <td className="py-2.5">
                      {o.status === "refunded" ? (
                        <span className="rounded-full bg-[#FF9F0A]/20 px-2.5 py-0.5 text-[10.5px] font-semibold text-[#FFD60A]">
                          Refunded
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => refundMut.mutate(o.order_id)}
                          disabled={refundMut.isPending}
                          className="inline-flex items-center gap-1 rounded-full border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[10.5px] font-medium text-zinc-200 hover:bg-[#FF453A]/20 hover:text-[#FF6961]"
                        >
                          <RotateCcw className="h-3 w-3" />
                          Refund
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {opsTab === "shipments" && (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-white/[0.08] text-[10.5px] uppercase tracking-wider text-zinc-500">
                  <th className="py-2 pr-3">Tracking #</th>
                  <th className="py-2 pr-3">Order / Recipient</th>
                  <th className="py-2 pr-3">Carrier &amp; Tier</th>
                  <th className="py-2 pr-3">Origin → Dest</th>
                  <th className="py-2 pr-3">Latest Checkpoint</th>
                  <th className="py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                {(shipmentsQ.data?.shipments ?? []).map((s) => {
                  const latestCp = s.checkpoints[s.checkpoints.length - 1];
                  return (
                    <tr key={s.shipment_id} className="hover:bg-white/[0.02]">
                      <td className="py-2.5 pr-3 font-mono-code font-semibold text-[#FFD60A]">
                        {s.tracking_number}
                      </td>
                      <td className="py-2.5 pr-3">
                        <div className="font-mono-code text-white">{s.order_id}</div>
                        <div className="text-[10.5px] text-zinc-400">{s.customer_name}</div>
                      </td>
                      <td className="py-2.5 pr-3">
                        <div className="font-semibold text-zinc-200">{s.carrier}</div>
                        <div className="text-[10.5px] text-zinc-500">
                          {s.service_level} · {s.weight_kg}kg · {s.eta_days}d ETA
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 font-mono-code text-[11px] text-zinc-300">
                        {s.warehouse} → {s.destination_region}
                      </td>
                      <td className="py-2.5 pr-3 text-zinc-300">
                        {latestCp ? `${latestCp.location}: ${latestCp.detail}` : "—"}
                      </td>
                      <td className="py-2.5">
                        <span
                          className={`rounded-full px-2.5 py-0.5 font-mono-code text-[10.5px] font-semibold ${
                            s.status === "delivered"
                              ? "bg-[#30D158]/20 text-[#5CE17E]"
                              : s.status === "out_for_delivery"
                                ? "bg-[#0A84FF]/20 text-[#64D2FF]"
                                : "bg-[#FF9F0A]/20 text-[#FFD60A]"
                          }`}
                        >
                          {s.status.replaceAll("_", " ")}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {opsTab === "notifications" && (
          <div className="mt-4 space-y-2">
            {(notificationsQ.data?.notifications ?? []).map((n) => (
              <div
                key={n.notification_id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/[0.06] bg-black/35 px-4 py-2.5 text-xs"
              >
                <div className="flex items-center gap-3 min-w-0">
                  <span
                    className={`inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-xl ${
                      n.channel === "email"
                        ? "bg-[#0A84FF]/20 text-[#64D2FF]"
                        : n.channel === "sms"
                          ? "bg-[#30D158]/20 text-[#5CE17E]"
                          : "bg-[#BF5AF2]/20 text-[#DA8FFF]"
                    }`}
                  >
                    {n.channel === "email" ? (
                      <Mail className="h-3.5 w-3.5" />
                    ) : n.channel === "sms" ? (
                      <MessageSquare className="h-3.5 w-3.5" />
                    ) : (
                      <Webhook className="h-3.5 w-3.5" />
                    )}
                  </span>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-white">{n.subject}</span>
                      <span className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono-code text-[10px] text-zinc-300">
                        {n.provider}
                      </span>
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-zinc-400">
                      To <span className="font-mono-code text-zinc-300">{n.recipient}</span> ·{" "}
                      {n.preview}
                    </div>
                  </div>
                </div>
                <span className="rounded-full bg-[#30D158]/20 px-2.5 py-0.5 font-mono-code text-[10.5px] font-semibold text-[#5CE17E]">
                  {n.status}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
