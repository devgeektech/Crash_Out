-- Migration: 009_merch_raw_products.sql
-- Raw Printify catalog products configured in the app, and per-episode variant choices.

ALTER TABLE merch_blanks ADD COLUMN IF NOT EXISTS image_url TEXT NOT NULL DEFAULT '';
ALTER TABLE merch_drop_products ADD COLUMN IF NOT EXISTS variant_ids JSONB NOT NULL DEFAULT '[]'::jsonb;

UPDATE merch_blanks SET printify_blueprint_id = 1382, printify_provider_id = 99, product_type = 'T-shirts',
    catalog_title = 'Unisex Oversized Boxy Tee · Bella+Canvas 3010'
WHERE id = 'oversized-tee' AND printify_blueprint_id IS NULL;
UPDATE merch_blanks SET printify_blueprint_id = 77, printify_provider_id = 99, product_type = 'Hoodies',
    catalog_title = 'Unisex Heavy Blend™ Hooded Sweatshirt · Gildan 18500'
WHERE id = 'hoodie' AND printify_blueprint_id IS NULL;
UPDATE merch_blanks SET printify_blueprint_id = 49, printify_provider_id = 99, product_type = 'Sweatshirts',
    catalog_title = 'Unisex Heavy Blend™ Crewneck Sweatshirt · Gildan 18000'
WHERE id = 'sweatshirt' AND printify_blueprint_id IS NULL;
UPDATE merch_blanks SET printify_blueprint_id = 478, printify_provider_id = 99, product_type = 'Mugs',
    catalog_title = 'Ceramic Mug, (11oz, 15oz) · Generic brand', colors = '', sizes = '11oz, 15oz'
WHERE id = 'mug' AND printify_blueprint_id IS NULL;
UPDATE merch_blanks SET printify_blueprint_id = 1447, printify_provider_id = 99, product_type = 'Caps',
    catalog_title = 'Classic Dad Cap · Yupoong 6245CM'
WHERE id = 'cap' AND printify_blueprint_id IS NULL;

-- Retire the products chosen from Printify's My products list.
UPDATE merch_drop_products SET status = 'skipped'
WHERE blank_id LIKE 'pf-%' AND printify_product_id = '';
UPDATE merch_drops SET status = 'designed', error_message = ''
WHERE status = 'create_failed'
  AND NOT EXISTS (
      SELECT 1 FROM merch_drop_products p
      WHERE p.drop_id = merch_drops.id AND p.printify_product_id <> ''
  );
