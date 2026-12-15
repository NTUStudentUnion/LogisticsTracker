import { CircleCheck, TriangleAlert, Upload } from "lucide-react";
import { useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation, useCommittees, useRoles } from "@/api/hooks";
import { CommitteeMultiPicker } from "@/components/pickers";
import {
  Badge,
  Button,
  Checkbox,
  ErrorNote,
  Field,
  Modal,
  Notice,
  Select,
  Spinner,
  Table,
  Td,
  Textarea,
  Th,
  useToast,
} from "@/components/ui";
import {
  MAX_BULK_USERS,
  prepareRows,
  readRows,
  serverListProblem,
  serverRowProblems,
  summarise,
  toRequest,
  type PreparedRow,
} from "@/lib/bulkUsers";
import { TELEGRAM_EXAMPLE } from "@/lib/profile";

/** The most a file may hold: the API refuses a request body over 1 MiB, and 200 people are a few dozen kilobytes. */
const MAX_FILE_BYTES = 512 * 1024;

const EXAMPLE = [
  `ann.lee@e.ntu.edu.sg, Ann Lee, 9123 4567, ${TELEGRAM_EXAMPLE}`,
  "bob.tan@e.ntu.edu.sg, Bob Tan",
  "cy.ng@e.ntu.edu.sg",
].join("\n");

const people = (count: number) => `${count} ${count === 1 ? "person" : "people"}`;

/**
 * Add many people at once. The list is read and checked here, in the browser, so every problem shows at once;
 * the server checks it all again and adds everyone or no one (`POST /api/v1/users/bulk/`), so a list with one
 * bad row changes nothing and can simply be corrected and sent again.
 */
export function BulkInviteDialog({ onClose }: { onClose: () => void }) {
  const roles = useRoles();
  const committees = useCommittees();
  const toast = useToast();
  const textarea = useRef<HTMLTextAreaElement | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);

  const [text, setText] = useState("");
  const [fileName, setFileName] = useState<string | null>(null);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [roleId, setRoleId] = useState("");
  const [committeeIds, setCommitteeIds] = useState<number[]>([]);
  const [sendInvitations, setSendInvitations] = useState(true);

  const loaded = !!roles.data && !!committees.data;
  const read = useMemo(() => readRows(text), [text]);
  const rows = useMemo(
    () =>
      roles.data && committees.data
        ? prepareRows(read.rows, roles.data, committees.data, { role: roleId, committees: committeeIds })
        : [],
    [read.rows, roles.data, committees.data, roleId, committeeIds],
  );
  const summary = summarise(rows);
  // Only active committees can be given to anyone new (the single invitation does the same).
  const committeeChoices = useMemo(
    () => committees.data?.filter((committee) => committee.is_active),
    [committees.data],
  );

  const save = useApiMutation(
    (toSend: PreparedRow[]) =>
      call(api.POST("/api/v1/users/bulk/", { body: toRequest(toSend, sendInvitations) })),
    {
      invalidate: [["users"]],
      toastError: false,
      onSuccess: (result) => {
        const count = result.users.length;
        toast.success(sendInvitations ? `${people(count)} invited.` : `${people(count)} added.`);
        onClose();
      },
    },
  );
  const refused = save.error instanceof ApiError ? save.error.body : undefined;
  const refusedRows = useMemo(() => serverRowProblems(refused), [refused]);
  const refusedList = serverListProblem(refused);

  /** Anything the person changes makes an earlier refusal out of date, and the row numbers it names too. */
  const changed = () => save.reset();

  const chooseFile = async (file: File | undefined) => {
    if (!file) return;
    setFileProblem(null);
    if (/\.xlsx?$/i.test(file.name)) {
      setFileProblem(
        "That is an Excel file. Save it as CSV first (File, then Save as, then CSV), or paste the cells here.",
      );
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setFileProblem(`That file is too big. A list of ${MAX_BULK_USERS} people is far smaller than this.`);
      return;
    }
    try {
      setText(await file.text());
      setFileName(file.name);
      changed();
    } catch {
      setFileProblem("That file could not be read.");
    }
  };

  const canSend = loaded && summary.blocked === null && summary.withProblems === 0 && refusedRows.size === 0;

  return (
    <Modal
      wide="xl"
      open
      onOpenChange={(next) => !next && onClose()}
      title="Add many people"
      description="Paste a list or choose a CSV file. Only people added here can sign in, using their Microsoft account."
      initialFocus={textarea}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="bulk-form" loading={save.isPending} disabled={!canSend}>
            {sendInvitations ? "Invite" : "Add"} {canSend ? people(rows.length) : "people"}
          </Button>
        </>
      }
    >
      <form
        id="bulk-form"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          if (canSend) save.mutate(rows);
        }}
      >
        <Field
          label="The list"
          hint="One person per line: email, name, phone, Telegram. Only the email is needed. A first line with column names (Email, Name, Phone, Telegram, Role, Committees) lets you give some people their own role or committees."
        >
          <Textarea
            ref={textarea}
            rows={6}
            className="font-mono text-[13px]"
            value={text}
            spellCheck={false}
            placeholder={EXAMPLE}
            onChange={(event) => {
              setText(event.target.value);
              setFileName(null);
              changed();
            }}
          />
        </Field>
        <div className="flex flex-wrap items-center gap-3">
          <input
            ref={fileInput}
            type="file"
            accept=".csv,.tsv,.txt,text/csv,text/plain"
            className="sr-only"
            tabIndex={-1}
            aria-label="Choose a CSV file"
            onChange={(event) => {
              void chooseFile(event.target.files?.[0]);
              event.target.value = ""; // so the same file can be chosen again after editing it
            }}
          />
          <Button variant="secondary" size="sm" onClick={() => fileInput.current?.click()}>
            <Upload className="size-4" aria-hidden /> Choose a CSV file
          </Button>
          {fileName && <span className="text-[13px] text-ink-muted">Read {fileName}.</span>}
        </div>
        {fileProblem && <ErrorNote error={fileProblem} />}

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Role for everyone" required hint="Used for anyone whose line does not name a role.">
            <Select
              value={roleId}
              onChange={(event) => {
                setRoleId(event.target.value);
                changed();
              }}
            >
              <option value="">Choose a role…</option>
              {roles.data?.map((role) => (
                <option key={role.id} value={role.id}>
                  {role.name}
                </option>
              ))}
            </Select>
          </Field>
          <div>
            <p className="mb-1 text-[13px] font-medium">Committees for everyone</p>
            <CommitteeMultiPicker
              label="Committees for everyone"
              committees={committeeChoices}
              values={committeeIds.map(String)}
              onChange={(values) => {
                setCommitteeIds(values.map(Number));
                changed();
              }}
            />
            <p className="mt-1 text-xs text-ink-muted">Used for anyone whose line does not name any.</p>
          </div>
        </div>

        <Checkbox
          label="Email each person to say they have access"
          description="The same email as when you invite one person. Untick to add people without telling them yet."
          checked={sendInvitations}
          onChange={(event) => {
            setSendInvitations(event.target.checked);
            changed();
          }}
        />

        {(roles.isPending || committees.isPending) && <Spinner />}
        {(roles.isError || committees.isError) && <ErrorNote error={roles.error ?? committees.error} />}
        {read.problem && <ErrorNote error={read.problem} />}

        {loaded && rows.length > 0 && (
          <section aria-label="What will be added" className="space-y-2">
            <p role="status" className="flex items-center gap-2 font-medium">
              {summary.withProblems === 0 && summary.blocked === null ? (
                <CircleCheck className="size-4 text-tone-teal-ink" aria-hidden />
              ) : (
                <TriangleAlert className="size-4 text-danger" aria-hidden />
              )}
              {summary.blocked ??
                (summary.withProblems === 0
                  ? `${people(rows.length)} ready to add.`
                  : `${summary.ready} of ${people(rows.length)} ready. ${summary.withProblems} ${summary.withProblems === 1 ? "line needs" : "lines need"} fixing before anyone can be added.`)}
            </p>
            <div className="max-h-72 overflow-y-auto rounded-lg border border-line">
              <Table>
                <thead>
                  <tr>
                    <Th>Row</Th>
                    <Th>Person</Th>
                    <Th>Role and committees</Th>
                    <Th>Contact</Th>
                    <Th>Check</Th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, index) => {
                    const problems = [...row.problems, ...(refusedRows.get(index) ?? [])];
                    return (
                      <tr
                        key={`${row.line}-${index}`}
                        className={problems.length > 0 ? "bg-danger-tint" : undefined}
                      >
                        <Td className="whitespace-nowrap text-ink-muted">{row.line}</Td>
                        <Td className="min-w-52">
                          <span className="font-medium">{row.display_name || "Name left blank"}</span>
                          <span className="block text-[13px] break-all text-ink-muted">
                            {row.email || "–"}
                          </span>
                        </Td>
                        <Td>
                          {row.roleName || "–"}
                          <span className="block text-[13px] text-ink-muted">
                            {row.committeeNames.length > 0 ? row.committeeNames.join(", ") : "No committees"}
                          </span>
                        </Td>
                        <Td className="text-[13px]">
                          {row.phone || row.telegram ? (
                            <>
                              {row.phone && <span className="block">{row.phone}</span>}
                              {row.telegram && <span className="block">{row.telegram}</span>}
                            </>
                          ) : (
                            "–"
                          )}
                        </Td>
                        <Td className="text-[13px]">
                          {problems.length === 0 ? (
                            <Badge tone={row.needsRole ? "yellow" : "teal"}>
                              {row.needsRole ? "Needs a role" : "Ready"}
                            </Badge>
                          ) : (
                            <ul className="space-y-0.5 text-danger">
                              {problems.map((problem) => (
                                <li key={problem}>{problem}</li>
                              ))}
                            </ul>
                          )}
                        </Td>
                      </tr>
                    );
                  })}
                </tbody>
              </Table>
            </div>
          </section>
        )}

        {refusedRows.size > 0 && (
          <Notice tone="danger" title="Nobody was added" role="alert">
            The rows marked above were refused. Fix them in the list and try again: nobody will be added
            twice.
          </Notice>
        )}
        {refusedList && <ErrorNote error={refusedList} />}
        {refusedRows.size === 0 && !refusedList && <ErrorNote error={save.error} />}
      </form>
    </Modal>
  );
}
