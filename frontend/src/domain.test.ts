import { describe, expect, it } from "vitest";
import { parseJwtClaims, sessionFromToken } from "./auth/cognito";

describe("ATITHI-SATKAAR auth helpers", () => {
  it("parses valid JWT claims and sets ownerId from sub", () => {
    const exp = Math.floor(Date.now() / 1000) + 3600;
    const payload = btoa(
      JSON.stringify({
        sub: "judge-demo-synthetic",
        judge_demo: true,
        exp,
      })
    );
    const fakeJwt = `eyJhbGciOiJIUzI1NiJ9.${payload}.sig`;
    const claims = parseJwtClaims(fakeJwt);
    expect(claims?.sub).toBe("judge-demo-synthetic");
    const sess = sessionFromToken(fakeJwt);
    expect(sess.isAuthenticated).toBe(true);
    expect(sess.isJudgeDemo).toBe(true);
    expect(sess.ownerId).toBe("judge-demo-synthetic");
  });

  it("rejects expired or malformed tokens", () => {
    const expiredPayload = btoa(
      JSON.stringify({ sub: "user-1", exp: Math.floor(Date.now() / 1000) - 60 })
    );
    const expiredJwt = `eyJhbGciOiJIUzI1NiJ9.${expiredPayload}.sig`;
    expect(sessionFromToken(expiredJwt).isAuthenticated).toBe(false);
    expect(parseJwtClaims("not-a-jwt")).toBeNull();
  });
});
