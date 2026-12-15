import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  MAX_BULK_USERS,
  parseDelimited,
  prepareRows,
  readRows,
  serverListProblem,
  serverRowProblems,
  summarise,
  toRequest,
  type CommitteeRef,
  type Defaults,
  type RoleRef,
} from "./bulkUsers";

const ROLES: RoleRef[] = [
  { id: 1, name: "Admin" },
  { id: 2, name: "Committee Member" },
  { id: 3, name: "Viewer" },
];
const COMMITTEES: CommitteeRef[] = [
  { id: 10, name: "OSC", full_name: "Operations Support Committee", is_active: true },
  { id: 11, name: "WIC", full_name: "Welfare and Information Committee", is_active: true },
  { id: 12, name: "OLD", full_name: "Retired Committee", is_active: false },
];
const MEMBER: Defaults = { role: "2", committees: [] };

const prepare = (text: string, defaults: Defaults = MEMBER) =>
  prepareRows(readRows(text).rows, ROLES, COMMITTEES, defaults);

describe("parseDelimited", () => {
  it("reads commas, with Windows or Unix line ends and blank lines skipped", () => {
    const records = parseDelimited("a@x.sg,Ann\r\n\r\nb@x.sg,Bob\n");
    expect(records.map((record) => record.cells)).toEqual([
      ["a@x.sg", "Ann"],
      ["b@x.sg", "Bob"],
    ]);
    expect(records.map((record) => record.line)).toEqual([1, 3]);
  });

  it("reads what a spreadsheet copies: tabs", () => {
    expect(parseDelimited("a@x.sg\tAnn\t9123\n").map((record) => record.cells)).toEqual([
      ["a@x.sg", "Ann", "9123"],
    ]);
  });

  it("reads semicolons when there are no commas", () => {
    expect(parseDelimited("a@x.sg;Ann").map((record) => record.cells)).toEqual([["a@x.sg", "Ann"]]);
  });

  it("lets a quoted cell hold the delimiter, a doubled quote and a line break", () => {
    const [record] = parseDelimited('a@x.sg,"Lee, ""AJ"" Ann","line one\nline two",x');
    expect(record?.cells).toEqual(["a@x.sg", 'Lee, "AJ" Ann', "line one\nline two", "x"]);
  });

  it("counts the lines a quoted break takes, so the next record says where it really is", () => {
    const records = parseDelimited('a@x.sg,"two\nlines"\nb@x.sg,Bob');
    expect(records.map((record) => record.line)).toEqual([1, 3]);
  });

  it("ignores the byte-order mark that Excel writes", () => {
    expect(parseDelimited("\uFEFFEmail,Name\na@x.sg,Ann")[0]?.cells).toEqual(["Email", "Name"]);
  });

  it("gives nothing for nothing", () => {
    expect(parseDelimited("")).toEqual([]);
    expect(parseDelimited("  \n\n  ")).toEqual([]);
  });
});

describe("readRows without a header", () => {
  it("takes email, name, phone, Telegram, in that order", () => {
    const { rows } = readRows("ann@x.sg, Ann Lee, 9123 4567, @ann_lee\nbob@x.sg");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toMatchObject({
      line: 1,
      email: "ann@x.sg",
      name: "Ann Lee",
      phone: "9123 4567",
      telegram: "@ann_lee",
    });
    expect(rows[1]).toMatchObject({ line: 2, email: "bob@x.sg", name: "", phone: "", telegram: "" });
  });

  it("reads a list of addresses on one line, as a mail program writes them", () => {
    const { rows } = readRows('Ann Lee <ann@x.sg>; bob@x.sg; "Tan, Cy" <cy@x.sg>');
    expect(rows.map((row) => [row.email, row.name])).toEqual([
      ["ann@x.sg", "Ann Lee"],
      ["bob@x.sg", ""],
      ["cy@x.sg", "Tan, Cy"],
    ]);
  });

  it("reads a name written with the address", () => {
    const { rows } = readRows("Ann Lee <ann@x.sg>, 9123");
    expect(rows[0]).toMatchObject({ email: "ann@x.sg", name: "Ann Lee", phone: "9123" });
  });

  it("does not mistake a Telegram handle for an address", () => {
    const { rows } = readRows("ann@x.sg, Ann, 9123, @ann_lee");
    expect(rows).toHaveLength(1);
  });
});

describe("readRows with a header", () => {
  it("finds columns by name, in any order, ignoring the ones it does not know", () => {
    const { rows, problem } = readRows(
      "Notes,Telegram Username,E-mail,Full name\nhi,@ann_lee,ann@x.sg,Ann Lee\n,@bob_tan,bob@x.sg,",
    );
    expect(problem).toBeNull();
    expect(rows.map((row) => [row.line, row.email, row.name, row.telegram])).toEqual([
      [2, "ann@x.sg", "Ann Lee", "@ann_lee"],
      [3, "bob@x.sg", "", "@bob_tan"],
    ]);
  });

  it("reads Role and Committees columns", () => {
    const { rows } = readRows("email,role,committees\nann@x.sg,Viewer,OSC;WIC");
    expect(rows[0]).toMatchObject({ role: "Viewer", committees: "OSC;WIC" });
  });

  it("says so when the header has no Email column", () => {
    const { rows, problem } = readRows("Name,Phone\nAnn,9123");
    expect(rows).toEqual([]);
    expect(problem).toMatch(/Email/);
  });

  it("does not take a first line with an address in it for a header", () => {
    const { rows } = readRows("ann@x.sg, Name, Phone");
    expect(rows).toHaveLength(1);
    expect(rows[0]?.email).toBe("ann@x.sg");
  });
});

describe("prepareRows", () => {
  it("gives every row the role and committees chosen above the list", () => {
    const [row] = prepare("ann@x.sg", { role: "3", committees: [10, 11] });
    expect(row).toMatchObject({
      role: 3,
      roleName: "Viewer",
      committees: [10, 11],
      committeeNames: ["OSC", "WIC"],
      problems: [],
    });
  });

  it("lets a row name its own role and committees, by short or full name, in any capitals", () => {
    const [row] = prepare("email,role,committees\nann@x.sg,viewer,osc;welfare and information committee", {
      role: "2",
      committees: [10],
    });
    expect(row).toMatchObject({ role: 3, committees: [10, 11], problems: [] });
  });

  it("names a row's own committees instead of adding to the default", () => {
    const [row] = prepare("email,committees\nann@x.sg,WIC", { role: "2", committees: [10] });
    expect(row?.committees).toEqual([11]);
  });

  it("cleans what was typed: addresses are lower-cased, a Telegram username gets its @", () => {
    const [row] = prepare(" Ann.Lee@X.sg , Ann , 9123 , ann_lee ");
    expect(row).toMatchObject({ email: "ann.lee@x.sg", telegram: "@ann_lee", phone: "9123", problems: [] });
  });

  it("takes the username out of a t.me link", () => {
    expect(prepare("ann@x.sg,Ann,,https://t.me/ann_lee")[0]?.telegram).toBe("@ann_lee");
  });

  it("finds what is wrong with each row, in words", () => {
    const rows = prepare(
      [
        "email,name,phone,telegram,role,committees",
        "not-an-address,,,,,",
        ",Ann,,,,",
        "ok@x.sg,,,exa mple,,",
        "ok2@x.sg,,,,Boss,",
        "ok3@x.sg,,,,,Nowhere",
        "ok4@x.sg,,,,,OLD",
        `ok5@x.sg,${"n".repeat(121)},,,,`,
        `ok6@x.sg,,${"9".repeat(41)},,,`,
      ].join("\n"),
    );
    expect(rows.map((row) => row.problems)).toEqual([
      ["“not-an-address” is not an email address."],
      ["There is no email address."],
      ["“exa mple” is not a Telegram username (it starts with @)."],
      ["There is no role called “Boss”."],
      ["There is no committee called “Nowhere”."],
      ["“OLD” has been switched off."],
      ["The name is longer than 120 characters."],
      ["Keep the phone number to 40 characters or fewer."],
    ]);
  });

  it("waits for a role when none was chosen and the row names none, without blaming the row", () => {
    const rows = prepare("email,role\nann@x.sg,\nbob@x.sg,Viewer", { role: "", committees: [] });
    expect(rows.map((row) => [row.role, row.needsRole, row.problems])).toEqual([
      [null, true, []],
      [3, false, []],
    ]);
    expect(summarise(rows).blocked).toBe(
      "Choose a role for everyone above, or give each person one in the list.",
    );
    expect(summarise(rows).withProblems).toBe(0);
  });

  it("refuses the same address twice, case aside, and says where it was first", () => {
    const rows = prepare("ann@x.sg\nbob@x.sg\nANN@x.sg");
    expect(rows.map((row) => row.problems)).toEqual([[], [], ["Already listed on row 1."]]);
  });
});

describe("summarise", () => {
  it("counts rows that can be sent and rows that cannot", () => {
    const summary = summarise(prepare("ann@x.sg\nnot-an-address\nbob@x.sg"));
    expect(summary).toEqual({ ready: 2, withProblems: 1, blocked: null });
  });

  it("blocks an empty list and a list that is too long", () => {
    expect(summarise([]).blocked).toMatch(/nobody/);
    const many = Array.from({ length: MAX_BULK_USERS + 1 }, (_, index) => `p${index}@x.sg`).join("\n");
    expect(summarise(prepare(many)).blocked).toBe(
      `Add at most ${MAX_BULK_USERS} people at a time. This list has ${MAX_BULK_USERS + 1}.`,
    );
    expect(summarise(prepare(many.split("\n").slice(0, MAX_BULK_USERS).join("\n"))).blocked).toBeNull();
  });
});

describe("toRequest", () => {
  it("sends what the server takes, leaving a blank name out so one is guessed", () => {
    const rows = prepare("ann@x.sg, Ann Lee, 9123, @ann_lee\nbob@x.sg", { role: "2", committees: [10] });
    expect(toRequest(rows, false)).toEqual({
      users: [
        {
          email: "ann@x.sg",
          display_name: "Ann Lee",
          phone: "9123",
          telegram: "@ann_lee",
          role: 2,
          committees: [10],
        },
        { email: "bob@x.sg", phone: "", telegram: "", role: 2, committees: [10] },
      ],
      send_invitations: false,
    });
  });
});

describe("what the server says back", () => {
  it("reads the refused rows, which DRF keys by position", () => {
    const problems = serverRowProblems({
      users: {
        "1": { email: ["This email has already been registered."] },
        "3": { telegram: ["Enter a Telegram username."], role: ["This field is required."] },
      },
    });
    expect([...problems]).toEqual([
      [1, ["Email: This email has already been registered."]],
      [3, ["Telegram: Enter a Telegram username.", "Role: This field is required."]],
    ]);
  });

  it("reads a list of every row too", () => {
    const problems = serverRowProblems({ users: [{}, { email: ["Bad."] }] });
    expect([...problems]).toEqual([[1, ["Email: Bad."]]]);
  });

  it("finds nothing in an answer about something else", () => {
    expect(serverRowProblems(undefined).size).toBe(0);
    expect(serverRowProblems({ detail: "No." }).size).toBe(0);
    expect(serverRowProblems({ users: { non_field_errors: ["Empty."] } }).size).toBe(0);
  });

  it("reads a problem with the list as a whole", () => {
    expect(serverListProblem({ users: { non_field_errors: ["This list may not be empty."] } })).toBe(
      "This list may not be empty.",
    );
    expect(serverListProblem({ users: { "1": { email: ["x"] } } })).toBeNull();
    expect(serverListProblem(undefined)).toBeNull();
  });
});

describe("the limit", () => {
  it("equals the backend's", () => {
    let source: string;
    try {
      source = readFileSync(new URL("../../../backend/apps/core/limits.py", import.meta.url), "utf8");
    } catch {
      return; // backend/ is not mounted (the frontend container): nothing to compare against.
    }
    expect(source).toMatch(new RegExp(`^MAX_BULK_USERS = ${MAX_BULK_USERS}\\b`, "m"));
  });
});
