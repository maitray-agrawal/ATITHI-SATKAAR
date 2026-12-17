const COGNITO_DOMAIN = import.meta.env.VITE_COGNITO_DOMAIN || "";
const COGNITO_CLIENT_ID = import.meta.env.VITE_COGNITO_CLIENT_ID || "";
const TOKEN_STORAGE_KEY = "atithi_satkaar_auth_token";

export interface AuthSession {
  mode: "cognito" | "jwt";
  isAuthenticated: boolean;
  isJudgeDemo: boolean;
  ownerId: string;
  token: string | null;
}

export function isCognitoConfigured(): boolean {
  return Boolean(COGNITO_DOMAIN && COGNITO_CLIENT_ID);
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  const hash = window.location.hash;
  if (hash && hash.includes("id_token=")) {
    const params = new URLSearchParams(hash.slice(1));
    const idToken = params.get("id_token");
    if (idToken) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, idToken);
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
      return idToken;
    }
  }
  return window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
}

export function storeAuthToken(token: string): void {
  if (typeof window !== "undefined") {
    window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
  }
}

export function clearAuthToken(): void {
  if (typeof window !== "undefined") {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export function buildCognitoLoginUrl(): string {
  const redirectUri = encodeURIComponent(window.location.origin);
  return `https://${COGNITO_DOMAIN}/login?client_id=${encodeURIComponent(
    COGNITO_CLIENT_ID
  )}&response_type=token&scope=email+openid+profile&redirect_uri=${redirectUri}`;
}

export function parseJwtClaims(token: string): Record<string, unknown> | null {
  try {
    const parts = token.split(".");
    if (parts.length !== 3) return null;
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const json = atob(base64);
    return JSON.parse(json) as Record<string, unknown>;
  } catch {
    return null;
  }
}

export function sessionFromToken(token: string | null): AuthSession {
  const mode = isCognitoConfigured() ? "cognito" : "jwt";
  if (!token) {
    return {
      mode,
      isAuthenticated: false,
      isJudgeDemo: false,
      ownerId: "",
      token: null,
    };
  }
  const claims = parseJwtClaims(token);
  const exp = typeof claims?.exp === "number" ? claims.exp : 0;
  if (!claims || (exp > 0 && exp * 1000 <= Date.now())) {
    clearAuthToken();
    return {
      mode,
      isAuthenticated: false,
      isJudgeDemo: false,
      ownerId: "",
      token: null,
    };
  }
  const sub = String(claims.sub || "");
  const isJudgeDemo =
    Boolean(claims.judge_demo) || sub.startsWith("judge-demo");
  return {
    mode,
    isAuthenticated: Boolean(sub),
    isJudgeDemo,
    ownerId: sub,
    token,
  };
}
