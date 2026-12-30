-- One color is chosen to review a product preview. Shopify still receives every Merch Products variant.

ALTER TABLE merch_drop_products ADD COLUMN IF NOT EXISTS review_color VARCHAR(80) NOT NULL DEFAULT '';
