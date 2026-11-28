import { describe, expect, it } from "vitest";
import { initials, label } from "./me";

describe("who is signed in, in the top bar", () => {
  it("initials: two words of the name, else the start of the email; the token and an open server by kind", () => {
    expect(initials({ kind: "member", name: "Ligang Yan", email: "a@x.com" })).toBe("LY");
    expect(initials({ kind: "member", name: "  bo  ", email: "a@x.com" })).toBe("BO");
    expect(initials({ kind: "member", name: null, email: "zed@x.com" })).toBe("ZE");
    expect(initials({ kind: "machine", name: null, email: null })).toBe("MT");
    expect(initials({ kind: "local", name: null, email: null })).toBe("LO");
  });

  it("label: the name, else the email", () => {
    expect(label({ kind: "member", name: "Bo", email: "b@x.com" })).toBe("Bo");
    expect(label({ kind: "member", name: null, email: "b@x.com" })).toBe("b@x.com");
    expect(label({ kind: "machine", name: null, email: null })).toBe("Master token");
  });
});
