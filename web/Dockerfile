FROM node:22.18-alpine

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund && sha256sum package.json package-lock.json > node_modules/.qatra-deps
COPY . .
EXPOSE 3000
CMD ["npm", "run", "dev"]
