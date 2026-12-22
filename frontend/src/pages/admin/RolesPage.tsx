import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import type { Role } from "@/api/types";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  ErrorNote,
  Field,
  Input,
  Modal,
  PageHeader,
  QueryGate,
  Row,
  RowHeading,
  Rows,
  Table,
  Td,
  Textarea,
  Th,
} from "@/components/ui";
import { plural } from "@/lib/format";

const ROLE_KEYS = [["roles"]];

function RoleDialog({ role, onClose }: { role: Role | null; onClose: () => void }) {
  const catalogue = useQuery({
    queryKey: ["permissions"],
    queryFn: () => call(api.GET("/api/v1/permissions/")),
    staleTime: 5 * 60 * 1000,
  });
  const [name, setName] = useState(role?.name ?? "");
  const [description, setDescription] = useState(role?.description ?? "");
  const [granted, setGranted] = useState<string[]>(role?.permissions ?? []);
  const locked = role?.grants_all ?? false;
  const toggle = (code: string) =>
    setGranted(
      granted.includes(code) ? granted.filter((candidate) => candidate !== code) : [...granted, code],
    );

  const save = useApiMutation(
    () => {
      const body = { name, description, permissions: granted };
      return role
        ? call(api.PATCH("/api/v1/roles/{id}/", { params: { path: { id: role.id } }, body }))
        : call(api.POST("/api/v1/roles/", { body }));
    },
    {
      invalidate: [...ROLE_KEYS, ["me"]],
      toastError: false,
      success: role ? "Role updated." : "Role created.",
      onSuccess: onClose,
    },
  );
  const fieldError = (field: string) =>
    save.error instanceof ApiError ? save.error.fields[field] : undefined;

  // Group the flat catalogue for display, keeping the server's order.
  const groups: { name: string; items: NonNullable<typeof catalogue.data> }[] = [];
  for (const permission of catalogue.data ?? []) {
    const group = groups.find((candidate) => candidate.name === permission.group);
    if (group) group.items.push(permission);
    else groups.push({ name: permission.group, items: [permission] });
  }

  return (
    <Modal
      wide
      open
      onOpenChange={(next) => !next && onClose()}
      title={role ? `Edit ${role.name}` : "New role"}
      description={
        locked
          ? "This role holds every permission, including ones added in future, so it cannot be edited."
          : role?.is_system
            ? "This is a built-in role. You can change what it allows, but not its name."
            : "Tick what people with this role are allowed to do."
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          {!locked && (
            <Button type="submit" form="role-form" loading={save.isPending}>
              {role ? "Save changes" : "Create role"}
            </Button>
          )}
        </>
      }
    >
      <form
        id="role-form"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Name" required error={fieldError("name")}>
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
            disabled={!!role?.is_system}
          />
        </Field>
        <Field label="Description" error={fieldError("description")}>
          <Textarea
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            rows={2}
            disabled={locked}
          />
        </Field>
        <QueryGate query={catalogue}>
          <div className="space-y-4">
            {groups.map((group) => (
              <fieldset key={group.name} className="rounded-lg border border-line p-3">
                <legend className="px-1 text-xs font-semibold text-ink-muted">{group.name}</legend>
                <div className="space-y-2">
                  {group.items.map((permission) => (
                    <label key={permission.code} className="flex cursor-pointer items-start gap-3">
                      <input
                        type="checkbox"
                        className="mt-1 accent-brand"
                        checked={locked || granted.includes(permission.code)}
                        disabled={locked}
                        onChange={() => toggle(permission.code)}
                      />
                      <span>
                        <span className="block font-medium">{permission.label}</span>
                        <span className="block text-sm text-ink-muted">{permission.description}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </fieldset>
            ))}
          </div>
        </QueryGate>
        <ErrorNote error={save.error} />
      </form>
    </Modal>
  );
}

const permissionsAllowed = (role: Role) =>
  role.grants_all ? "Everything" : `${role.permissions?.length ?? 0} allowed`;

export function RolesPage() {
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => call(api.GET("/api/v1/roles/")) });
  const [editing, setEditing] = useState<Role | "new" | null>(null);
  const [deleting, setDeleting] = useState<Role | null>(null);

  const remove = useApiMutation(
    (role: Role) => call(api.DELETE("/api/v1/roles/{id}/", { params: { path: { id: role.id } } })),
    {
      invalidate: ROLE_KEYS,
      toastError: false,
      success: "Role deleted.",
      onSuccess: () => setDeleting(null),
    },
  );

  const roleActions = (role: Role) => (
    <>
      <Button variant="ghost" size="sm" onClick={() => setEditing(role)}>
        {role.grants_all ? "View" : "Edit"}
      </Button>
      {!role.is_system && (
        <Button variant="ghost" size="sm" onClick={() => setDeleting(role)}>
          Delete
        </Button>
      )}
    </>
  );

  return (
    <>
      <PageHeader
        title="Roles"
        subtitle="A role is a set of permissions. Give each person the role that fits what they do."
        actions={<Button onClick={() => setEditing("new")}>New role</Button>}
      />
      <QueryGate query={roles}>
        <Card padded={false}>
          <Rows>
            {roles.data?.map((role) => (
              <Row key={role.id}>
                <RowHeading
                  title={role.name}
                  aside={
                    <span className="text-sm text-ink-muted">
                      {plural(role.user_count, "person", "people")}
                    </span>
                  }
                />
                <p className="flex flex-wrap items-center gap-2 text-sm">
                  {role.is_system && <Badge tone="blue">Built in</Badge>}
                  {permissionsAllowed(role)}
                </p>
                {role.description && <p className="text-sm text-ink-muted">{role.description}</p>}
                <div className="mt-1 -ml-3 flex flex-wrap">{roleActions(role)}</div>
              </Row>
            ))}
          </Rows>
          <Table from="md">
            <thead>
              <tr>
                <Th>Role</Th>
                <Th>Permissions</Th>
                <Th align="right">People</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {roles.data?.map((role) => (
                <tr key={role.id} className="hover:bg-surface-hover">
                  <Td>
                    <span className="font-medium">{role.name}</span>
                    {role.is_system && (
                      <span className="ml-2">
                        <Badge tone="blue">Built in</Badge>
                      </span>
                    )}
                    {role.description && (
                      <span className="block text-sm text-ink-muted">{role.description}</span>
                    )}
                  </Td>
                  <Td>{permissionsAllowed(role)}</Td>
                  <Td align="right">{role.user_count}</Td>
                  <Td align="right" className="whitespace-nowrap">
                    {roleActions(role)}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Card>
      </QueryGate>
      {editing && <RoleDialog role={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {deleting && (
        <ConfirmDialog
          title={`Delete ${deleting.name}`}
          description={
            deleting.user_count > 0
              ? `${deleting.user_count} people still have this role, so it cannot be deleted until you move them to another role.`
              : "This cannot be undone."
          }
          confirmLabel="Delete role"
          loading={remove.isPending}
          error={remove.error}
          onConfirm={() => remove.mutate(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}
    </>
  );
}
