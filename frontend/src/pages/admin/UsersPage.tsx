import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation, useCommittees, useRoles } from "@/api/hooks";
import { PAGE_SIZE, type User } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { CommitteeMultiPicker } from "@/components/pickers";
import { TelegramInput } from "@/components/TelegramInput";
import {
  Badge,
  Button,
  Card,
  Checkbox,
  ConfirmDialog,
  EmptyState,
  ErrorNote,
  Field,
  Input,
  SearchInput,
  Modal,
  PageHeader,
  Pagination,
  Row,
  RowHeading,
  Rows,
  ListSkeleton,
  Select,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { inviteNameHint } from "@/lib/displayName";
import { formatDateTime } from "@/lib/format";
import { PHONE_MAX_LENGTH, TELEGRAM_EXAMPLE, normaliseTelegram } from "@/lib/profile";
import { useUrlState } from "@/lib/urlState";
import { BulkInviteDialog } from "./BulkInviteDialog";

const USER_KEYS = [["users"]];

function UserDialog({ user, onClose }: { user: User | null; onClose: () => void }) {
  const roles = useRoles();
  const committees = useCommittees();
  const { user: me } = useAuth();
  const [fields, setFields] = useState({
    email: user?.email ?? "",
    display_name: user?.display_name ?? "",
    phone: user?.phone ?? "",
    telegram: user?.telegram ?? "",
    role: user ? String(user.role) : "",
    committees: user?.committees ?? [],
    is_active: user?.is_active ?? true,
  });
  const set = <K extends keyof typeof fields>(key: K, value: (typeof fields)[K]) =>
    setFields({ ...fields, [key]: value });
  // A committee that has been switched off stays on a person who already has it, but cannot be given to anyone else.
  const committeeChoices = useMemo(
    () =>
      committees.data?.filter((committee) => committee.is_active || fields.committees.includes(committee.id)),
    [committees.data, fields.committees],
  );

  const save = useApiMutation(
    () => {
      const body = {
        email: fields.email,
        display_name: fields.display_name,
        phone: fields.phone,
        telegram: normaliseTelegram(fields.telegram),
        role: Number(fields.role),
        committees: fields.committees,
        is_active: fields.is_active,
      };
      return user
        ? call(api.PATCH("/api/v1/users/{id}/", { params: { path: { id: user.id } }, body }))
        : call(api.POST("/api/v1/users/", { body }));
    },
    {
      invalidate: USER_KEYS,
      toastError: false,
      success: user ? "User updated." : "Invitation sent.",
      onSuccess: onClose,
    },
  );
  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);

  return (
    <Modal
      wide
      open
      onOpenChange={(next) => !next && onClose()}
      title={user ? `Edit ${user.display_name}` : "Invite someone"}
      description={
        user
          ? undefined
          : "They are emailed to say they have access. Only people invited here can sign in, using their Microsoft account."
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="user-form" loading={save.isPending}>
            {user ? "Save changes" : "Send invitation"}
          </Button>
        </>
      }
    >
      <form
        id="user-form"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Email"
            required
            hint="Their Microsoft (school) email address."
            error={fieldError("email")}
          >
            <Input
              type="email"
              value={fields.email}
              onChange={(event) => set("email", event.target.value)}
              required
              disabled={!!user && !user.invitation_pending}
            />
          </Field>
          <Field label="Name" hint={inviteNameHint(user)} error={fieldError("display_name")}>
            <Input
              value={fields.display_name}
              onChange={(event) => set("display_name", event.target.value)}
            />
          </Field>
          <Field label="Role" required error={fieldError("role")}>
            <Select value={fields.role} onChange={(event) => set("role", event.target.value)} required>
              <option value="">Choose a role…</option>
              {roles.data?.map((role) => (
                <option key={role.id} value={role.id}>
                  {role.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Phone" error={fieldError("phone")}>
            <Input
              type="tel"
              value={fields.phone}
              onChange={(event) => set("phone", event.target.value)}
              maxLength={PHONE_MAX_LENGTH}
            />
          </Field>
          <Field
            label="Telegram"
            hint={`The @ is added for you, for example ${TELEGRAM_EXAMPLE}.`}
            error={fieldError("telegram")}
          >
            <TelegramInput value={fields.telegram} onValueChange={(value) => set("telegram", value)} />
          </Field>
        </div>
        <div>
          <p className="mb-1 text-sm font-medium">Committees</p>
          <p className="mb-2 text-sm text-ink-muted">
            People see loans and storage for their own committees, unless their role lets them see everyone's.
          </p>
          <CommitteeMultiPicker
            label="Committees"
            committees={committeeChoices}
            values={fields.committees.map(String)}
            onChange={(values) => set("committees", values.map(Number))}
          />
          <ErrorNote error={fieldError("committees")} />
        </div>
        {user && (
          <Checkbox
            label="Can sign in"
            description={
              user.id === me?.id
                ? "You cannot deactivate yourself."
                : "Untick to stop this person signing in. Their history is kept."
            }
            checked={fields.is_active}
            disabled={user.id === me?.id}
            onChange={(event) => set("is_active", event.target.checked)}
          />
        )}
        <ErrorNote error={save.error} />
      </form>
    </Modal>
  );
}

export function UsersPage() {
  const { user: me } = useAuth();
  const [state, set, page] = useUrlState({ q: "", role: "", show: "active" });
  const roles = useRoles();
  const committees = useCommittees();
  const committeeNames = (user: User) =>
    (user.committees ?? [])
      .map((id) => committees.data?.find((committee) => committee.id === id)?.name)
      .filter(Boolean)
      .join(", ") || "–";
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [addingMany, setAddingMany] = useState(false);
  const [withdrawing, setWithdrawing] = useState<User | null>(null);
  const [unlinking, setUnlinking] = useState<User | null>(null);
  const queryClient = useQueryClient();

  const users = useQuery({
    queryKey: ["users", state.q, state.role, state.show, page],
    queryFn: () =>
      call(
        api.GET("/api/v1/users/", {
          params: {
            query: {
              search: state.q || undefined,
              role: state.role ? Number(state.role) : undefined,
              is_active: state.show === "inactive" ? false : state.show === "active" ? true : undefined,
              page,
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
  });

  const resend = useApiMutation(
    (user: User) =>
      call(api.POST("/api/v1/users/{id}/resend-invite/", { params: { path: { id: user.id } } })),
    { invalidate: USER_KEYS, success: "Invitation sent again." },
  );

  const remove = useApiMutation(
    (user: User) => call(api.DELETE("/api/v1/users/{id}/", { params: { path: { id: user.id } } })),
    {
      invalidate: USER_KEYS,
      toastError: false,
      success: "Invitation withdrawn.",
      onSuccess: () => setWithdrawing(null),
    },
  );

  // For someone who lost their Telegram account. The server refuses a person this administrator may not manage,
  // or one who is no longer linked, and says why; either way the list is fetched again so it shows the truth.
  const unlinkTelegram = useApiMutation(
    (user: User) =>
      call(api.POST("/api/v1/users/{id}/unlink-telegram/", { params: { path: { id: user.id } } })),
    {
      invalidate: USER_KEYS,
      toastError: false,
      success: "Telegram unlinked.",
      onSuccess: () => setUnlinking(null),
      onError: () => void queryClient.invalidateQueries({ queryKey: USER_KEYS[0] }),
    },
  );

  /** What can be done to one person: the same buttons in the table and in the rows. */
  const userActions = (user: User) => (
    <>
      {user.invitation_pending && user.is_active && (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => resend.mutate(user)}
          loading={resend.isPending && resend.variables?.id === user.id}
        >
          Resend invite
        </Button>
      )}
      <Button variant="ghost" size="sm" onClick={() => setEditing(user)}>
        Edit
      </Button>
      {user.telegram_linked && (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            unlinkTelegram.reset();
            setUnlinking(user);
          }}
          aria-label={`Unlink Telegram for ${user.display_name}`}
        >
          Unlink Telegram
        </Button>
      )}
      {user.invitation_pending && user.id !== me?.id && (
        <Button variant="ghost" size="sm" onClick={() => setWithdrawing(user)}>
          Withdraw
        </Button>
      )}
    </>
  );

  /** Where the person stands: switched off, invited and yet to sign in, or when they last did. */
  const signIn = (user: User) =>
    !user.is_active ? (
      <Badge tone="neutral">Deactivated</Badge>
    ) : user.invitation_pending ? (
      <Badge tone="yellow">Invited</Badge>
    ) : user.last_login ? (
      formatDateTime(user.last_login)
    ) : (
      "–"
    );

  return (
    <>
      <PageHeader
        title="Users"
        subtitle="Only people listed here can sign in."
        actions={
          <>
            <Button variant="secondary" onClick={() => setAddingMany(true)}>
              Add many people
            </Button>
            <Button onClick={() => setEditing("new")}>Invite someone</Button>
          </>
        }
      />
      <Card padded={false}>
        <div className="flex flex-wrap gap-3 border-b border-line p-4">
          <SearchInput
            label="Search users"
            placeholder="Search by name or email"
            value={state.q}
            onChange={(event) => set({ q: event.target.value })}
          />
          <Select
            aria-label="Role"
            className="w-48"
            value={state.role}
            onChange={(event) => set({ role: event.target.value })}
          >
            <option value="">All roles</option>
            {roles.data?.map((role) => (
              <option key={role.id} value={role.id}>
                {role.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Status"
            className="w-40"
            value={state.show}
            onChange={(event) => set({ show: event.target.value })}
          >
            <option value="active">Can sign in</option>
            <option value="inactive">Deactivated</option>
            <option value="all">Everyone</option>
          </Select>
        </div>

        {users.isPending && <ListSkeleton />}
        {users.isError && (
          <div className="p-4">
            <ErrorNote error={users.error} />
          </div>
        )}
        {users.data && users.data.results.length === 0 && <EmptyState title="No users found" />}
        {users.data && users.data.results.length > 0 && (
          <>
            <Rows from="lg">
              {users.data.results.map((user) => (
                <Row key={user.id}>
                  <RowHeading
                    title={
                      <>
                        {user.display_name}
                        {user.id === me?.id && (
                          <span className="ml-1 text-xs font-normal text-ink-muted">(you)</span>
                        )}
                      </>
                    }
                    aside={<span className="text-sm text-ink-muted">{signIn(user)}</span>}
                  />
                  <p className="text-sm break-all text-ink-muted">{user.email}</p>
                  <p className="text-sm">
                    {user.role_name}
                    {committeeNames(user) && <span className="text-ink-muted">, {committeeNames(user)}</span>}
                  </p>
                  <div className="mt-1 -ml-3 flex flex-wrap">{userActions(user)}</div>
                </Row>
              ))}
            </Rows>
            <Table from="lg">
              <thead>
                <tr>
                  <Th>Name</Th>
                  <Th>Role</Th>
                  <Th>Committees</Th>
                  <Th>Contact</Th>
                  <Th>Last sign-in</Th>
                  <Th />
                </tr>
              </thead>
              <tbody>
                {users.data.results.map((user) => (
                  <tr key={user.id} className="hover:bg-surface-hover">
                    <Td>
                      <span className="font-medium">{user.display_name}</span>
                      {user.id === me?.id && <span className="ml-1 text-xs text-ink-muted">(you)</span>}
                      <span className="block text-sm text-ink-muted">{user.email}</span>
                    </Td>
                    <Td>{user.role_name}</Td>
                    <Td className="max-w-56">{committeeNames(user)}</Td>
                    <Td className="text-sm">
                      {user.phone || user.telegram || user.telegram_linked ? (
                        <>
                          {user.phone && <span className="block">{user.phone}</span>}
                          {(user.telegram || user.telegram_linked) && (
                            <span className="flex flex-wrap items-center gap-1.5">
                              {user.telegram ? (
                                <span>{user.telegram}</span>
                              ) : (
                                <span className="text-ink-muted">Telegram</span>
                              )}
                              {user.telegram_linked && (
                                <Badge tone={user.telegram_verified ? "teal" : "blue"}>
                                  <span className="sr-only">Telegram </span>
                                  {user.telegram_verified ? "Verified" : "Linked"}
                                </Badge>
                              )}
                            </span>
                          )}
                        </>
                      ) : (
                        <span className="text-ink-muted">–</span>
                      )}
                    </Td>
                    <Td className="whitespace-nowrap">{signIn(user)}</Td>
                    <Td align="right" className="whitespace-nowrap">
                      {userActions(user)}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination
              page={page}
              count={users.data.count}
              pageSize={PAGE_SIZE}
              onPage={(next) => set({ page: String(next) })}
            />
          </>
        )}
      </Card>
      {editing && <UserDialog user={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {addingMany && <BulkInviteDialog onClose={() => setAddingMany(false)} />}
      {withdrawing && (
        <ConfirmDialog
          title="Withdraw this invitation"
          description={`${withdrawing.email} has not signed in yet. They will no longer be able to, unless you invite them again.`}
          confirmLabel="Withdraw invitation"
          loading={remove.isPending}
          error={remove.error}
          onConfirm={() => remove.mutate(withdrawing)}
          onClose={() => setWithdrawing(null)}
        />
      )}
      {unlinking && (
        <ConfirmDialog
          title="Unlink Telegram"
          description={`${unlinking.display_name}’s Telegram account stops working with the bot straight away, and they get no more notifications there. They can link it again themselves.`}
          confirmLabel="Unlink Telegram"
          cancelLabel="Keep it linked"
          loading={unlinkTelegram.isPending}
          error={unlinkTelegram.error}
          onConfirm={() => unlinkTelegram.mutate(unlinking)}
          onClose={() => {
            unlinkTelegram.reset();
            setUnlinking(null);
          }}
        />
      )}
    </>
  );
}
