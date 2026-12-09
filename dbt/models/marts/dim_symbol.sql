select
    symbol,
    base_asset,
    quote_asset,
    asset_name
from {{ ref('symbols') }}
