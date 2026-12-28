-- Migration: 008_merch_ai_design.sql
-- AI-generated merch designs stored in S3, and the five default products in black and white.

ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_url TEXT NOT NULL DEFAULT '';
ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_preview_url TEXT NOT NULL DEFAULT '';
ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS cap_design_url TEXT NOT NULL DEFAULT '';
ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS cap_preview_url TEXT NOT NULL DEFAULT '';
ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_source VARCHAR(32) NOT NULL DEFAULT '';
ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_note TEXT NOT NULL DEFAULT '';

ALTER TABLE merch_blanks ADD COLUMN IF NOT EXISTS print_position VARCHAR(64) NOT NULL DEFAULT 'front';
ALTER TABLE merch_blanks ADD COLUMN IF NOT EXISTS design_kind VARCHAR(16) NOT NULL DEFAULT 'main';
ALTER TABLE merch_blanks ADD COLUMN IF NOT EXISTS catalog_title TEXT NOT NULL DEFAULT '';

DELETE FROM merch_blanks WHERE id = 'sticker' AND printify_blueprint_id IS NULL;

INSERT INTO merch_blanks (id, label, product_type, colors, sizes, print_width, print_height,
                          retail_price_usd, collection_under_15, enabled, sort_order, design_kind)
VALUES
    ('oversized-tee', 'T-shirt', 'Apparel', 'Black, White', 'S, M, L, XL, 2XL', 4500, 5400, 34.00, FALSE, TRUE, 1, 'main'),
    ('hoodie', 'Hoodie', 'Apparel', 'Black, White', 'S, M, L, XL, 2XL', 4500, 5400, 54.00, FALSE, TRUE, 2, 'main'),
    ('sweatshirt', 'Sweatshirt', 'Apparel', 'Black, White', 'S, M, L, XL, 2XL', 4500, 5400, 48.00, FALSE, TRUE, 3, 'main'),
    ('mug', 'Mug', 'Drinkware', 'Black, White', '11oz', 2700, 1140, 22.00, FALSE, TRUE, 4, 'main'),
    ('cap', 'Cap', 'Accessories', 'Black, White', 'One size', 1650, 750, 28.00, FALSE, TRUE, 5, 'cap')
ON CONFLICT (id) DO UPDATE SET
    label = EXCLUDED.label,
    colors = EXCLUDED.colors,
    sizes = EXCLUDED.sizes,
    enabled = TRUE,
    sort_order = EXCLUDED.sort_order,
    design_kind = EXCLUDED.design_kind,
    updated_at = NOW()
WHERE merch_blanks.printify_blueprint_id IS NULL;

UPDATE merch_blanks SET design_kind = 'cap' WHERE id = 'cap';

-- Drops laid out by the old composer need a new AI design before review.
UPDATE merch_drops SET status = 'approved'
WHERE status = 'designed' AND design_url = ''
  AND NOT EXISTS (
      SELECT 1 FROM merch_drop_products p
      WHERE p.drop_id = merch_drops.id AND p.printify_product_id <> ''
  );
