# Revenue OS — Railway Deployment Guide

## Prerequisites
- Railway account (railway.app)
- Stripe account with API keys
- GitHub repo with this code

## Step 1: Login to Railway CLI
```bash
railway login
```

## Step 2: Create Project
```bash
railway init
# Select: "+ New Project" > "+ Deploy from GitHub repo"
# Or connect your existing repo
```

## Step 3: Add PostgreSQL Database
```bash
railway add postgresql
```
This auto-sets DATABASE_URL.

## Step 4: Add Redis
```bash
railway add redis
```
This auto-sets REDIS_URL.

## Step 5: Set Environment Variables
```bash
railway variables set APP_ENV=production
railway variables set CORS_ORIGINS=https://your-app.up.railway.app
railway variables set JWT_SECRET=GENERATE_WITH_PYTHON
railway variables set STRIPE_SECRET_KEY=sk_live_YOUR_KEY
railway variables set STRIPE_WEBHOOK_SECRET=whsec_YOUR_SECRET
```

## Step 6: Deploy
```bash
railway up
```

## Step 7: Get Your URL
```bash
railway domain
```

## Step 8: Configure Stripe Webhook
In Stripe Dashboard:
1. Go to Developers > Webhooks
2. Add endpoint: https://your-domain.up.railway.app/api/webhooks/stripe
3. Select events: checkout.session.completed, payment_intent.succeeded, payment_intent.payment_failed
4. Copy the webhook signing secret to STRIPE_WEBHOOK_SECRET

## Step 9: Seed Products (one-time)
```bash
railway run python scripts/setup.py
```

## Step 10: Verify
```bash
curl https://your-domain.up.railway.app/health
curl https://your-domain.up.railway.app/api/products/
```

## Production Checklist
- Real Stripe keys (not test)
- Strong JWT_SECRET (48+ chars)
- CORS_ORIGINS set to your domain
- WEBHOOK_SECRET from Stripe
- PostgreSQL and Redis added
- Single worker (denylist safety)
- SSL/HTTPS via Railway (automatic)
