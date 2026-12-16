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
/** An assistant the person signed in (OAuth), as opposed to one given a key by hand. */
export type AssistantConnection = S["OAuthConnection"];
/** What an assistant is asking for on the consent screen, checked by the server. */
export type AuthorizationDetails = S["AuthorizationDetails"];
/** Where the person's Telegram link stands (`GET /api/v1/me/telegram/`). */
export type TelegramStatus = S["TelegramStatus"];
export type TelegramAccount = S["TelegramAccount"];
/** `none`, `unverified`, `verified` or `mismatch`: how the typed handle stands against the linked account. */
export type TelegramHandleState = S["HandleStateEnum"];
/** What linking did to the typed handle: `filled`, `matches`, `mismatch` or `none`. */
export type TelegramHandleResult = S["HandleEnum"];
/** What the bot may do for the person: the same two choices an access key has. */
export type TelegramAccess = S["AccessAccessEnum"];
/** A started link: the `t.me` address to open. */
export type TelegramLinkStarted = S["LinkStarted"];
/** Which Telegram account a typed code belongs to (nothing is linked yet). */
export type TelegramPreview = S["Preview"];
/** The reply to confirming a link: what happened to the handle, and the new status. */
export type TelegramLinked = S["Linked"];

export interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export const PAGE_SIZE = 25;
