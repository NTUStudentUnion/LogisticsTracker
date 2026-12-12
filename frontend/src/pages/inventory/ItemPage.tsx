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
import { formatDate } from "@/lib/format";
import { ItemDialog } from "./ItemDialog";
import { ItemGallery } from "./ItemGallery";

/** One number in the stock panel. */
function Stat({
  label,
  value,
  strong,
  warn,
}: {
  label: string;
  value: number;
  strong?: boolean;
  warn?: boolean;
}) {
  return (
    <div className="rounded-lg bg-surface-sunken px-3 py-2">
      <dt className="text-xs font-semibold tracking-wide text-ink-muted uppercase">{label}</dt>
      <dd className={cn("mt-0.5 text-xl", strong && "font-semibold", warn && value > 0 && "text-danger")}>
        {value}
      </dd>
    </div>
  );
}

function StockCard({ item }: { item: ItemDetail }) {
  return (
    <Card>
      <h2 className="section-title mb-3">Stock</h2>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-2">
        <Stat label="Available" value={item.available} strong />
        <Stat label="In the room" value={item.in_room} />
        <Stat label="Owned" value={item.owned_qty ?? 0} />
        <Stat label="On loan" value={item.on_loan} />
        <Stat label="Reserved" value={item.reserved} />
        <Stat label="Damaged" value={item.damaged_qty ?? 0} warn />
      </dl>
      <p className="mt-3 text-[13px] text-ink-muted">
        Available is what is in the room, less what is already promised to approved loans.
      </p>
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
        <Link to="/inventory" className="text-[13px] font-medium text-brand hover:underline">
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
              <div className="grid items-start gap-6 lg:grid-cols-3 lg:grid-rows-[auto_1fr]">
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
