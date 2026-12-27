// Where the identity provider is. Keycloak in docker compose and the dev IdP both
// serve this issuer URL; in production it is the customer's Okta or Entra ID tenant.
export const OIDC_ISSUER = (process.env.NEXT_PUBLIC_OIDC_ISSUER || "http://localhost:8301/realms/invoiceflow").replace(
  /\/$/,
  "",
);
export const OIDC_CLIENT_ID = process.env.NEXT_PUBLIC_OIDC_CLIENT_ID || "invoiceflow-web";
