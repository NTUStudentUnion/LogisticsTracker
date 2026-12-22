import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError } from "@/api/client";
import { useItem } from "@/api/hooks";
import type { ItemDetail } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import {
  Badge,
  Button,
  Card,
  Detail,
  EmptyState,
  LinkButton,
  PageHeader,
  QueryGate,
  cn,
} from "@/components/ui";
import { StockMeter, StockSwatch } from "@/components/StockMeter";
import { formatDate } from "@/lib/format";
import { stockParts } from "@/lib/stock";
import { ItemDialog } from "./ItemDialog";
import { ItemGallery } from "./ItemGallery";

function StockCard({ item }: { item: ItemDetail }) {
  const parts = stockParts(item);
  return (
    <Card>
      <h2 className="section-title mb-2">Stock</h2>
      <p>
        <span className="font-heading text-4xl font-black text-brand tabular-nums">{item.available}</span>{" "}
        <span className="text-ink-muted">of {item.owned_qty ?? 0} available to borrow</span>
      </p>
      <StockMeter parts={parts} className="mt-3" />
      <dl className="mt-3 divide-y divide-line">
        {parts.map((part) => (
          <div key={part.key} className="flex items-center gap-2 py-2">
            <StockSwatch part={part.key} />
            <dt className="flex-1">{part.label}</dt>
            <dd
              className={cn(
                "font-semibold tabular-nums",
                part.key === "damaged" && part.value > 0 && "text-danger",
              )}
            >
              {part.value}
            </dd>
          </div>
        ))}
        <div className="flex items-center gap-2 py-2 text-ink-muted">
          <dt className="flex-1">In the room, including reserved</dt>
          <dd className="tabular-nums">{item.in_room}</dd>
        </div>
      </dl>
    </Card>
  );
}

export function ItemPage() {
  const params = useParams();
  const id = Number(params.id);
  const { can } = useAuth();
  const manage = can("inventory.manage");
  const query = useItem(id);
  const item = query.data;
  const [editing, setEditing] = useState(false);

  const notFound = !Number.isFinite(id) || (query.error instanceof ApiError && query.error.status === 404);

  return (
    <>
      <p className="mb-2">
        <Link to="/inventory" className="text-sm font-medium text-brand hover:underline">
          ← All equipment
        </Link>
      </p>
      {notFound ? (
        <Card>
          <EmptyState
            title="Equipment not found"
            action={<LinkButton to="/inventory">Back to the inventory</LinkButton>}
          >
            It may have been removed, or the link is wrong.
          </EmptyState>
        </Card>
      ) : (
        <QueryGate query={query}>
          {item && (
            <>
              <PageHeader
                record
                title={item.name}
                subtitle={
                  <span className="inline-flex flex-wrap items-center gap-2">
                    {item.owner_name}
                    {!item.is_active && <Badge tone="neutral">Retired</Badge>}
                  </span>
                }
                actions={
                  manage && (
                    <Button variant="secondary" onClick={() => setEditing(true)}>
                      Edit
                    </Button>
                  )
                }
              />
              {/* On a phone the order is stock, photos, details. On a wide screen the photos take the left
                  two thirds and stock and details stack on the right. */}
              <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-3 lg:grid-rows-[auto_1fr]">
                <div className="lg:col-start-3 lg:row-start-1">
                  <StockCard item={item} />
                </div>
                <div className="lg:col-span-2 lg:col-start-1 lg:row-span-2 lg:row-start-1">
                  <ItemGallery key={item.id} item={item} manage={manage} />
                </div>
                <Card className="lg:col-start-3 lg:row-start-2">
                  <h2 className="section-title mb-3">Details</h2>
                  <dl className="space-y-3">
                    <Detail label="Belongs to">{item.owner_name}</Detail>
                    <Detail label="Kept in">{item.location_name}</Detail>
                    <Detail label="Remarks">{item.remarks ?? ""}</Detail>
                    <Detail label="Status">
                      {item.is_active ? "Available to borrow" : "Retired: it cannot be requested"}
                    </Detail>
                    <Detail label="Last changed">{formatDate(item.updated_at)}</Detail>
                  </dl>
                </Card>
              </div>
              {editing && <ItemDialog item={item} onClose={() => setEditing(false)} />}
            </>
          )}
        </QueryGate>
      )}
    </>
  );
}
