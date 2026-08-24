import requests
import json

from datetime import datetime
from dataclasses import asdict

from typing import Any, Dict, List, Optional

from constants import OutOfStock
from cart import Cart
from product import (
    Product, Image, Variant, Weight, Stock,
    Attribute, AttributePair, AttributeGroup,
)


class ShopifyImporter:
    API_VERSION = "2026-07"
    PRODUCTS_PER_PAGE = 20
    VARIANTS_PER_PRODUCT = 100
    IMAGES_PER_PRODUCT = 20

    def __init__(self, cart: Cart) -> None:
        self.cart = cart

    @property
    def graphql_url(self) -> str:
        return (
            f"{self.cart.url}/admin/api/"
            f"{self.API_VERSION}/graphql.json"
        )

    @property
    def headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-Shopify-Access-Token": self.cart.token,
        }

    def _get_products_query(self) -> str:
        # NOTE: Collections da almaq olur. amma, hara əlavə edəcəyimi bilmirdim deyə saxladım.
        return f"""
            query GetProductsWithVariants($cursor: String) {{
                products(first: {self.PRODUCTS_PER_PAGE}, after: $cursor) {{
                    pageInfo {{
                        hasNextPage
                        endCursor
                    }}

                    edges {{
                        node {{
                            id
                            title
                            handle
                            descriptionHtml
                            vendor
                            productType
                            tags
                            status
                            status
                            totalInventory
                            createdAt
                            updatedAt

                            images(first: {self.IMAGES_PER_PRODUCT}) {{
                                edges {{
                                    node {{
                                        id
                                        url
                                        altText
                                        width
                                        height
                                    }}
                                }}
                            }}

                            variants(first: {self.VARIANTS_PER_PRODUCT}) {{
                                pageInfo {{
                                    hasNextPage
                                    endCursor
                                }}

                                edges {{
                                    node {{
                                        id
                                        title
                                        price
                                        compareAtPrice
                                        sku
                                        barcode

                                        selectedOptions {{
                                            name
                                            value
                                        }}

                                        image {{
                                            id
                                            url
                                            altText
                                        }}

                                        inventoryItem {{
                                            id
                                            sku

                                            measurement {{
                                                weight {{
                                                    value
                                                    unit
                                                }}
                                            }}

                                            inventoryLevels(first: 5) {{
                                                edges {{
                                                    node {{
                                                        location {{
                                                            id
                                                            name
                                                        }}

                                                        quantities(
                                                            names: ["available"]
                                                        ) {{
                                                            name
                                                            quantity
                                                        }}
                                                    }}
                                                }}
                                            }}
                                        }}
                                    }}
                                }}
                            }}
                        }}
                    }}
                }}
            }}
        """

    def _fetch_products(
        self,
        cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        response = requests.post(
            url=self.graphql_url,
            headers=self.headers,
            json={
                "query": self._get_products_query(),
                "variables": {
                    "cursor": cursor,
                },
            },
            timeout=30,
        )

        response.raise_for_status()

        payload = response.json()

        if payload.get("errors"):
            raise ValueError(
                f"Shopify GraphQL errors: {payload['errors']}"
            )

        return payload

    @staticmethod
    def _parse_images(
        image_edges: List[Dict[str, Any]],
    ) -> List[Image]:
        images = []

        for edge in image_edges:
            node = edge.get("node", {})

            images.append(
                Image(
                    id=node.get("id"),
                    name=node.get("altText"), # Shopify-da name yoxdu deyə altText istifadə etdim.
                    position=None,
                    path=node.get("url"),
                    base64_attachment=None,
                    is_cover=False,
                )
            )

        return images

    @staticmethod
    def _get_variant_stock(
        inventory_levels: List[Dict[str, Any]],
    ) -> Stock:
        total_stock = 0

        for edge in inventory_levels:
            node = edge.get("node", {})

            for quantity in node.get("quantities", []):
                if quantity.get("name") == "available": # name available olarsa, stok-un üzərinə gəlirik.
                    total_stock += quantity.get("quantity", 0)

        # out_of_stock_action = None verdim, əslində buna bənzər field-i
        # WEB-də əlavə etdim. Amma, graphQL-də buna uyğun data gəlmədi.
        return Stock(quantity=total_stock, out_of_stock_action=None)

    @staticmethod
    def _get_variant_image(
        variant_image: Optional[Dict[str, Any]],
    ) -> Optional[Image]:
        if not variant_image:
            return None

        return Image(
            id=variant_image.get('id'),
            name=variant_image.get('altText'),
            position=None,
            path=variant_image.get('url'),
            base64_attachment=None,
            is_cover=False,
        )

    def _parse_attribute_pairs(
        self,
        selected_options: list[dict],
    ) -> list[AttributePair]:
        attribute_pairs = []

        for option in selected_options:
            attribute = Attribute(
                id=None,
                name=option["value"],
                position=None,
                lang_id=None,
            )

            attribute_group = AttributeGroup(
                id=None,
                name=option["name"],
                lang_id=None,
                attributes={option["value"]: attribute},
            )

            attribute_pairs.append(
                AttributePair(
                    attribute=attribute,
                    attribute_group=attribute_group,
                )
            )

        return attribute_pairs

    def _parse_variants(
        self,
        variant_edges: List[Dict[str, Any]],
    ) -> List[Variant]:
        variants = []

        for edge in variant_edges:
            node = edge.get("node", {})
            inventory_item = node.get("inventoryItem") or {}

            measurement = inventory_item.get("measurement") or {}
            weight_data = measurement.get("weight") or {}

            inventory_levels = (
                inventory_item
                .get("inventoryLevels", {})
                .get("edges", [])
            )

            variant_image = self._get_variant_image(node.get('image'))

            variants.append(
                Variant(
                    id=node.get("id"),
                    price=node.get("price"),
                    stock=self._get_variant_stock(inventory_levels),
                    sku=node.get("sku") or inventory_item.get("sku"),
                    specific_prices=None,
                    images=[variant_image] if variant_image else [],
                    attribute_pairs=self._parse_attribute_pairs(
                        node.get("selectedOptions", [])
                    ),
                    barcode=node.get("barcode"),
                    weight=Weight(
                        value=weight_data.get("value"),
                        weight_unit=weight_data.get("unit"),
                    ),
                )
            )

        return variants

    def _get_stock(
        self,
        node: Dict[str, Any],
    ) -> Stock:
        if node.get('inventoryPolicy') == 'CONTINUE':
            out_of_stock_action = OutOfStock.CONTINUE
        else:
            out_of_stock_action = OutOfStock.DENY

        return Stock(
            # Product-da -> totalInventory; Variant-da -> inventoryQuantity
            quantity=node.get('totalInventory') or node.get('inventoryQuantity'),
            # NOTE: Birbaşa product ilə gəlmir, amma, variants içində olur.
            out_of_stock_action=out_of_stock_action
        )

    @staticmethod
    def parse_datetime(
        value: str | None
    ) -> datetime | None:
        if not value:
            return None

        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    def _parse_product(
        self,
        node: Dict[str, Any],
    ) -> Product:
        image_edges = (
            node.get("images", {})
            .get("edges", [])
        )

        variant_edges = (
            node.get("variants", {})
            .get("edges", [])
        )

        return Product(
            id=node.get("id"),
            name=node.get("title"),
            description=node.get("descriptionHtml"),
            short_description=None,
            shop_id=None,
            lang_id=None,
            meta_title=None,
            meta_description=None,
            # NOTE: Bunu da təxmini yazmışam.
            link_rewrite=node.get("handle"),
            price=0.0,
            cost=0.0,
            is_active=node.get("status") == "ACTIVE",
            is_virtual=None,
            images=self._parse_images(image_edges),
            sku=None,
            variants=self._parse_variants(variant_edges),
            # NOTE: manufacturers datası yox idi response-da.
            manufacturers=[],
            # NOTE: categories datası da gəlmir (productType var idi. Burda da id yoxdu)
            categories=[],
            # NOTE: specific_prices datası yox idi response-da.
            specific_prices=[],
            tags=node.get('tags'),
            # NOTE: is_taxable datası yox idi response-da.
            is_taxable=False,
            stock=self._get_stock(node),
            # NOTE: link_rewrite datası yox idi response-da.
            created_date=self.parse_datetime(node.get('createdAt')),
            updated_date=self.parse_datetime(node.get('updatedAt')),
            # NOTE: weight datası yox idi response-da.
            weight=None,
            # NOTE: barcode datası yox idi response-da.
            barcode=None,
        )

    @staticmethod
    def _pretty_print_products(products: List[Product]) -> None:
        print(
            json.dumps(
                [asdict(product) for product in products],
                indent=2,
                ensure_ascii=False,
                default=str,
            )
        )

    def start(self) -> List[Product]:
        products: List[Product] = []
        cursor: Optional[str] = None

        while True:
            payload = self._fetch_products(cursor)

            products_data = (
                payload
                .get("data", {})
                .get("products", {})
            )

            for edge in products_data.get("edges", []):
                node = edge.get("node", {})
                products.append(self._parse_product(node))

            page_info = products_data.get("pageInfo", {})

            if not page_info.get("hasNextPage"):
                break

            cursor = page_info.get("endCursor")

        self._pretty_print_products(products)

        return products


def get_importer(cart: Cart) -> ShopifyImporter:
    return ShopifyImporter(cart)
