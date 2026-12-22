/**
 * How the units of one piece of equipment divide up: what can be borrowed now, what is promised to approved
 * loans, what is out and what is damaged. Together they are what is owned (the server derives them; see
 * `apps/loans/stock.py`). Pure, so it is tested in Node.
 */
import type { ItemDetail } from "@/api/types";

export type StockKey = "available" | "reserved" | "out" | "damaged";

export interface StockPart {
  key: StockKey;
  label: string;
  value: number;
}

export function stockParts(
  item: Pick<ItemDetail, "available" | "reserved" | "on_loan" | "damaged_qty">,
): StockPart[] {
  // Never negative: a record can promise more than is in the room, and a bar has no negative length.
  const part = (key: StockKey, label: string, value: number) => ({ key, label, value: Math.max(0, value) });
  return [
    part("available", "Available", item.available),
    part("reserved", "Reserved for approved loans", item.reserved),
    part("out", "On loan", item.on_loan),
    part("damaged", "Damaged", item.damaged_qty ?? 0),
  ];
}
