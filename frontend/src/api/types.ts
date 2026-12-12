import type { components } from "./schema";

type S = components["schemas"];

export type Me = S["Me"];
export type Loan = S["Loan"];
export type LoanLine = S["LoanLine"];
export type LoanReturn = S["LoanReturn"];
export type LoanStatus = S["LoanStatusEnum"];
export type LoanCreate = S["LoanCreateRequest"];
export type LoanUpdate = S["PatchedLoanUpdateRequest"];
export type StorageCreate = S["StorageCreateRequest"];
export type StorageUpdate = S["PatchedStorageUpdateRequest"];
export type StorageEntry = S["StorageEntry"];
export type StorageStatus = S["StorageStatusEnum"];
export type StoredItem = S["StoredItem"];
export type Item = S["Item"];
export type ItemDetail = S["ItemDetail"];
export type ItemImage = S["ItemImage"];
export type Committee = S["Committee"];
export type Location = S["Location"];
export type Condition = S["Condition"];
export type User = S["User"];
export type Role = S["Role"];
export type PermissionDef = S["PermissionDef"];
export type AuditEntry = S["AuditEntry"];
export type EmailMessage = S["EmailMessage"];
export type SiteSettings = S["SiteSettings"];
export type Preference = S["Preference"];
export type Dashboard = S["Dashboard"];
/** A personal access token is called an "access key" in the UI. */
export type AccessKey = S["AccessToken"];
export type AccessKeyCreated = S["AccessTokenCreated"];
export type AccessKeyCreate = S["AccessTokenCreateRequest"];
export type AccessKeyScope = S["TokenScopeEnum"];
export type AccessKeyStatus = S["TokenStatusEnum"];
export type KeyExpiryDays = S["ExpiresInDaysEnum"];

export interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export const PAGE_SIZE = 25;
