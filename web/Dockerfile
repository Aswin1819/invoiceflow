# Frontend image. NEXT_PUBLIC_* variables are inlined into the JS bundle at
# build time, so the API URL must be passed as a build arg, not a runtime env.
FROM node:22-alpine
WORKDIR /app

ARG NEXT_PUBLIC_API_URL=http://localhost:8101
ARG NEXT_PUBLIC_OIDC_ISSUER=http://localhost:8301/realms/invoiceflow
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL NEXT_PUBLIC_OIDC_ISSUER=$NEXT_PUBLIC_OIDC_ISSUER
ENV NEXT_TELEMETRY_DISABLED=1

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npx next build

EXPOSE 3101
CMD ["npx", "next", "start", "-p", "3101"]
