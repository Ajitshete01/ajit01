from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import html
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


STATUSES = {
    "sales_orders": ("Draft", "Confirmed", "Fulfilled", "Cancelled"),
    "purchase_orders": ("Draft", "Ordered", "Received", "Cancelled"),
    "invoices": ("Unpaid", "Paid", "Overdue", "Void"),
}


def _money_to_cents(value):
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError("Enter a valid amount.") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Amounts must be zero or greater.")
    return int((amount * 100).quantize(Decimal("1")))


def _validate_date(value, label):
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except (AttributeError, ValueError) as exc:
        raise ValueError("{} must use YYYY-MM-DD format.".format(label)) from exc


def format_money(cents):
    return "${:,.2f}".format(cents / 100)


class Store:
    def __init__(self, database_path):
        self.connection = sqlite3.connect(str(database_path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._create_schema()

    def close(self):
        self.connection.close()

    def _create_schema(self):
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY,
                sku TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('Computers', 'Stationery')),
                unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0)
            );
            CREATE TABLE IF NOT EXISTS sales_orders (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers(id),
                order_date TEXT NOT NULL,
                status TEXT NOT NULL,
                UNIQUE(id, customer_id)
            );
            CREATE TABLE IF NOT EXISTS sales_order_items (
                id INTEGER PRIMARY KEY,
                sales_order_id INTEGER NOT NULL REFERENCES sales_orders(id) ON DELETE CASCADE,
                product_id INTEGER NOT NULL REFERENCES products(id),
                product_name TEXT NOT NULL,
                sku TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0)
            );
            CREATE TABLE IF NOT EXISTS purchase_orders (
                id INTEGER PRIMARY KEY,
                supplier_name TEXT NOT NULL,
                order_date TEXT NOT NULL,
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS purchase_order_items (
                id INTEGER PRIMARY KEY,
                purchase_order_id INTEGER NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
                product_id INTEGER NOT NULL REFERENCES products(id),
                product_name TEXT NOT NULL,
                sku TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                unit_cost_cents INTEGER NOT NULL CHECK(unit_cost_cents >= 0)
            );
            CREATE TABLE IF NOT EXISTS invoices (
                id INTEGER PRIMARY KEY,
                sales_order_id INTEGER NOT NULL UNIQUE,
                customer_id INTEGER NOT NULL,
                invoice_date TEXT NOT NULL,
                due_date TEXT NOT NULL,
                status TEXT NOT NULL,
                FOREIGN KEY(sales_order_id, customer_id)
                    REFERENCES sales_orders(id, customer_id)
            );
            CREATE TABLE IF NOT EXISTS invoice_items (
                id INTEGER PRIMARY KEY,
                invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
                product_name TEXT NOT NULL,
                sku TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0)
            );
            """
        )

    def list_customers(self):
        return self.connection.execute(
            "SELECT id, name, email, phone, address FROM customers ORDER BY name"
        ).fetchall()

    def create_customer(self, name, email="", phone="", address=""):
        name = name.strip()
        if not name:
            raise ValueError("Customer name is required.")
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO customers(name, email, phone, address) VALUES (?, ?, ?, ?)",
                (name, email.strip(), phone.strip(), address.strip()),
            )
        return cursor.lastrowid

    def list_products(self):
        return self.connection.execute(
            """
            SELECT id, sku, name, category, unit_price_cents
            FROM products ORDER BY category, name
            """
        ).fetchall()

    def create_product(self, sku, name, category, unit_price):
        sku, name = sku.strip(), name.strip()
        if not sku or not name:
            raise ValueError("Product SKU and name are required.")
        if category not in ("Computers", "Stationery"):
            raise ValueError("Choose Computers or Stationery as the category.")
        with self.connection:
            cursor = self.connection.execute(
                """
                INSERT INTO products(sku, name, category, unit_price_cents)
                VALUES (?, ?, ?, ?)
                """,
                (sku, name, category, _money_to_cents(unit_price)),
            )
        return cursor.lastrowid

    def create_sales_order(self, customer_id, order_date, items):
        order_date = _validate_date(order_date, "Order date")
        if not items:
            raise ValueError("Add at least one product to the sales order.")
        with self.connection:
            cursor = self.connection.execute(
                """
                INSERT INTO sales_orders(customer_id, order_date, status)
                VALUES (?, ?, 'Draft')
                """,
                (customer_id, order_date),
            )
            order_id = cursor.lastrowid
            for product_id, quantity in items:
                product = self.connection.execute(
                    "SELECT sku, name, unit_price_cents FROM products WHERE id = ?",
                    (product_id,),
                ).fetchone()
                if product is None:
                    raise ValueError("A selected product no longer exists.")
                quantity = self._validate_quantity(quantity)
                self.connection.execute(
                    """
                    INSERT INTO sales_order_items(
                        sales_order_id, product_id, product_name, sku,
                        quantity, unit_price_cents
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (order_id, product_id, product["name"], product["sku"],
                     quantity, product["unit_price_cents"]),
                )
        return order_id

    def list_sales_orders(self):
        return self.connection.execute(
            """
            SELECT so.id, so.order_date, c.name AS customer, so.status,
                   COALESCE(SUM(i.quantity * i.unit_price_cents), 0) AS total_cents
            FROM sales_orders so
            JOIN customers c ON c.id = so.customer_id
            LEFT JOIN sales_order_items i ON i.sales_order_id = so.id
            GROUP BY so.id
            ORDER BY so.id DESC
            """
        ).fetchall()

    def sales_order_choices(self):
        return self.connection.execute(
            """
            SELECT so.id, so.order_date, c.name AS customer
            FROM sales_orders so
            JOIN customers c ON c.id = so.customer_id
            WHERE NOT EXISTS (
                SELECT 1 FROM invoices i WHERE i.sales_order_id = so.id
            )
            ORDER BY so.id DESC
            """
        ).fetchall()

    def create_purchase_order(self, supplier_name, order_date, items):
        supplier_name = supplier_name.strip()
        if not supplier_name:
            raise ValueError("Supplier name is required.")
        order_date = _validate_date(order_date, "Order date")
        if not items:
            raise ValueError("Add at least one product to the purchase order.")
        with self.connection:
            cursor = self.connection.execute(
                """
                INSERT INTO purchase_orders(supplier_name, order_date, status)
                VALUES (?, ?, 'Draft')
                """,
                (supplier_name, order_date),
            )
            order_id = cursor.lastrowid
            for product_id, quantity, unit_cost in items:
                product = self.connection.execute(
                    "SELECT sku, name FROM products WHERE id = ?",
                    (product_id,),
                ).fetchone()
                if product is None:
                    raise ValueError("A selected product no longer exists.")
                self.connection.execute(
                    """
                    INSERT INTO purchase_order_items(
                        purchase_order_id, product_id, product_name, sku,
                        quantity, unit_cost_cents
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (order_id, product_id, product["name"], product["sku"],
                     self._validate_quantity(quantity), _money_to_cents(unit_cost)),
                )
        return order_id

    def list_purchase_orders(self):
        return self.connection.execute(
            """
            SELECT po.id, po.order_date, po.supplier_name, po.status,
                   COALESCE(SUM(i.quantity * i.unit_cost_cents), 0) AS total_cents
            FROM purchase_orders po
            LEFT JOIN purchase_order_items i ON i.purchase_order_id = po.id
            GROUP BY po.id
            ORDER BY po.id DESC
            """
        ).fetchall()

    def create_invoice(self, sales_order_id, invoice_date, due_date):
        invoice_date = _validate_date(invoice_date, "Invoice date")
        due_date = _validate_date(due_date, "Due date")
        with self.connection:
            order = self.connection.execute(
                "SELECT customer_id FROM sales_orders WHERE id = ?",
                (sales_order_id,),
            ).fetchone()
            if order is None:
                raise ValueError("The selected sales order no longer exists.")
            cursor = self.connection.execute(
                """
                INSERT INTO invoices(
                    sales_order_id, customer_id, invoice_date, due_date, status
                ) VALUES (?, ?, ?, ?, 'Unpaid')
                """,
                (sales_order_id, order["customer_id"], invoice_date, due_date),
            )
            invoice_id = cursor.lastrowid
            self.connection.execute(
                """
                INSERT INTO invoice_items(
                    invoice_id, product_name, sku, quantity, unit_price_cents
                )
                SELECT ?, product_name, sku, quantity, unit_price_cents
                FROM sales_order_items WHERE sales_order_id = ?
                """,
                (invoice_id, sales_order_id),
            )
        return invoice_id

    def list_invoices(self):
        return self.connection.execute(
            """
            SELECT i.id, i.invoice_date, i.due_date, c.name AS customer,
                   i.sales_order_id, i.status,
                   COALESCE(SUM(ii.quantity * ii.unit_price_cents), 0) AS total_cents
            FROM invoices i
            JOIN customers c ON c.id = i.customer_id
            LEFT JOIN invoice_items ii ON ii.invoice_id = i.id
            GROUP BY i.id
            ORDER BY i.id DESC
            """
        ).fetchall()

    def document_items(self, table, record_id):
        queries = {
            "sales_orders": (
                "SELECT sku, product_name, quantity, unit_price_cents AS amount_cents "
                "FROM sales_order_items WHERE sales_order_id = ? ORDER BY id",
            ),
            "purchase_orders": (
                "SELECT sku, product_name, quantity, unit_cost_cents AS amount_cents "
                "FROM purchase_order_items WHERE purchase_order_id = ? ORDER BY id",
            ),
            "invoices": (
                "SELECT sku, product_name, quantity, unit_price_cents AS amount_cents "
                "FROM invoice_items WHERE invoice_id = ? ORDER BY id",
            ),
        }
        if table not in queries:
            raise ValueError("This document type has no line items.")
        return self.connection.execute(queries[table][0], (record_id,)).fetchall()

    def update_status(self, table, record_id, status):
        if table not in STATUSES or status not in STATUSES[table]:
            raise ValueError("Invalid document status.")
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE {} SET status = ? WHERE id = ?".format(table),
                (status, record_id),
            )
            if cursor.rowcount == 0:
                raise ValueError("The selected document no longer exists.")

    def export_invoice_html(self, invoice_id, output_path):
        invoice = self.connection.execute(
            """
            SELECT i.id, i.invoice_date, i.due_date, i.status,
                   so.id AS order_id, c.name AS customer, c.email, c.phone, c.address
            FROM invoices i
            JOIN sales_orders so ON so.id = i.sales_order_id
            JOIN customers c ON c.id = i.customer_id
            WHERE i.id = ?
            """,
            (invoice_id,),
        ).fetchone()
        if invoice is None:
            raise ValueError("Invoice not found.")
        items = self.connection.execute(
            "SELECT sku, product_name, quantity, unit_price_cents "
            "FROM invoice_items WHERE invoice_id = ? ORDER BY id",
            (invoice_id,),
        ).fetchall()
        lines = []
        total_cents = 0
        for item in items:
            line_total = item["quantity"] * item["unit_price_cents"]
            total_cents += line_total
            lines.append(
                "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    html.escape(item["sku"]),
                    html.escape(item["product_name"]),
                    item["quantity"],
                    format_money(item["unit_price_cents"]),
                    format_money(line_total),
                )
            )
        address = html.escape(invoice["address"]).replace("\n", "<br>")
        customer_details = "<br>".join(
            value for value in (
                html.escape(invoice["customer"]),
                address,
                html.escape(invoice["email"]),
                html.escape(invoice["phone"]),
            ) if value
        )
        document = """<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Invoice #{invoice}</title>
<style>body{{font:16px Arial,sans-serif;max-width:900px;margin:40px auto;color:#222}}
table{{border-collapse:collapse;width:100%;margin-top:24px}}th,td{{border:1px solid #bbb;padding:10px;text-align:left}}
th{{background:#f2f2f2}}.total{{text-align:right;font-size:1.2em;margin-top:20px}}</style>
<h1>Invoice #{invoice}</h1>
<p>Invoice date: {invoice_date}<br>Due date: {due_date}<br>Status: {status}<br>
Sales order: #{order}</p><h2>Bill to</h2><p>{customer_details}</p>
<table><thead><tr><th>SKU</th><th>Product</th><th>Qty</th><th>Unit price</th><th>Line total</th></tr></thead>
<tbody>{lines}</tbody></table><p class="total">Total: {total}</p></html>
""".format(
            invoice=invoice["id"],
            invoice_date=html.escape(invoice["invoice_date"]),
            due_date=html.escape(invoice["due_date"]),
            status=html.escape(invoice["status"]),
            order=invoice["order_id"],
            customer_details=customer_details,
            lines="".join(lines),
            total=format_money(total_cents),
        )
        Path(output_path).write_text(document, encoding="utf-8")

    @staticmethod
    def _validate_quantity(value):
        try:
            quantity = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Quantity must be a whole number greater than zero.") from exc
        if quantity <= 0:
            raise ValueError("Quantity must be a whole number greater than zero.")
        return quantity


class EntryDialog(tk.Toplevel):
    def __init__(self, parent, title, fields):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.result = None
        self.widgets = {}
        body = ttk.Frame(self, padding=12)
        body.grid(sticky="nsew")
        for row, (key, label, choices, default) in enumerate(fields):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            if choices:
                widget = ttk.Combobox(body, values=choices, state="readonly", width=34)
                if default:
                    widget.set(default)
            else:
                widget = ttk.Entry(body, width=37)
                if default is not None:
                    widget.insert(0, default)
            widget.grid(row=row, column=1, sticky="ew", pady=4)
            self.widgets[key] = widget
        buttons = ttk.Frame(body)
        buttons.grid(row=len(fields), column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text="Continue", command=self._submit).pack(side="right")
        self.bind("<Return>", lambda _event: self._submit())
        self.transient(parent)
        self.grab_set()
        self.widgets[fields[0][0]].focus_set()
        self.wait_window()

    def _submit(self):
        self.result = {
            key: widget.get().strip() for key, widget in self.widgets.items()
        }
        self.destroy()


class LineItemDialog(tk.Toplevel):
    def __init__(self, parent, title, products, purchase=False, supplier=False):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.result = None
        self.products = products
        self.purchase = purchase
        self.supplier = supplier
        self.lines = []
        self.product_map = {
            "{} — {} ({})".format(p["sku"], p["name"], p["category"]): p
            for p in products
        }

        body = ttk.Frame(self, padding=12)
        body.grid(sticky="nsew")
        row = 0
        self.header_vars = {}
        if supplier:
            ttk.Label(body, text="Supplier").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            self.header_vars["supplier"] = ttk.Entry(body, width=37)
            self.header_vars["supplier"].grid(row=row, column=1, sticky="ew", pady=4)
            row += 1
        ttk.Label(body, text="Date (YYYY-MM-DD)").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
        self.header_vars["date"] = ttk.Entry(body, width=37)
        self.header_vars["date"].insert(0, date.today().isoformat())
        self.header_vars["date"].grid(row=row, column=1, sticky="ew", pady=4)
        row += 1
        self.customer_var = None
        if not purchase and not supplier:
            ttk.Label(body, text="Customer").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            self.customer_var = tk.StringVar()
            customers = parent.store.list_customers()
            self.customer_map = {
                "{} — {}".format(customer["id"], customer["name"]): customer
                for customer in customers
            }
            self.customer_combo = ttk.Combobox(
                body, textvariable=self.customer_var, values=list(self.customer_map),
                state="readonly", width=34,
            )
            self.customer_combo.grid(row=row, column=1, sticky="ew", pady=4)
            if customers:
                self.customer_combo.current(0)
            row += 1
        self.order_var = None
        if not purchase and not supplier:
            self.order_var = None

        if purchase:
            product_label = "Product"
            self.product_var = tk.StringVar()
            self.product_combo = ttk.Combobox(
                body, textvariable=self.product_var, values=list(self.product_map),
                state="readonly", width=34,
            )
            ttk.Label(body, text=product_label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            self.product_combo.grid(row=row, column=1, sticky="ew", pady=4)
            row += 1
        else:
            self.product_var = tk.StringVar()
            self.product_combo = ttk.Combobox(
                body, textvariable=self.product_var, values=list(self.product_map),
                state="readonly", width=34,
            )
            ttk.Label(body, text="Product").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            self.product_combo.grid(row=row, column=1, sticky="ew", pady=4)
            row += 1

        ttk.Label(body, text="Quantity").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
        self.quantity = ttk.Entry(body, width=37)
        self.quantity.insert(0, "1")
        self.quantity.grid(row=row, column=1, sticky="ew", pady=4)
        row += 1
        self.cost = None
        if purchase:
            ttk.Label(body, text="Unit cost").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            self.cost = ttk.Entry(body, width=37)
            self.cost.grid(row=row, column=1, sticky="ew", pady=4)
            row += 1
        self.tree = ttk.Treeview(body, columns=("sku", "product", "qty", "price"), show="headings", height=5)
        for column, heading, width in (
            ("sku", "SKU", 90), ("product", "Product", 190),
            ("qty", "Quantity", 75), ("price", "Unit price/cost", 120),
        ):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width)
        self.tree.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 4))
        row += 1
        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(buttons, text="Add item", command=self._add_item).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text="Save", command=self._save).pack(side="right")
        if products:
            self.product_combo.current(0)
        self.transient(parent)
        self.grab_set()
        self.wait_window()

    def _add_item(self):
        label = self.product_var.get()
        product = self.product_map.get(label)
        if product is None:
            messagebox.showerror("Missing product", "Select a product first.", parent=self)
            return
        try:
            quantity = int(self.quantity.get())
            if quantity <= 0:
                raise ValueError
            unit_cost = self.cost.get().strip() if self.cost is not None else None
            if self.purchase and not unit_cost:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid item", "Enter a whole quantity greater than zero and a unit cost.",
                parent=self,
            )
            return
        self.lines.append((product["id"], quantity, unit_cost))
        price = unit_cost if self.purchase else format_money(product["unit_price_cents"])
        self.tree.insert("", "end", values=(product["sku"], product["name"], quantity, price))

    def _save(self):
        if not self.lines:
            messagebox.showerror("No items", "Add at least one product.", parent=self)
            return
        if self.supplier and not self.header_vars["supplier"].get().strip():
            messagebox.showerror("Missing supplier", "Enter a supplier name.", parent=self)
            return
        customer_id = None
        if self.customer_var is not None:
            customer = self.customer_map.get(self.customer_var.get())
            if customer is None:
                messagebox.showerror("Missing customer", "Select a customer.", parent=self)
                return
            customer_id = customer["id"]
        self.result = {
            "date": self.header_vars["date"].get().strip(),
            "supplier": self.header_vars["supplier"].get().strip() if self.supplier else None,
            "customer_id": customer_id,
            "items": list(self.lines),
        }
        self.destroy()


class OrderManagerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Computer & Stationery Orders")
        self.root.geometry("940x560")
        self.store = Store(Path(__file__).with_name("sales_data.sqlite3"))
        self.root.store = self.store
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.trees = {}
        self._build_ui()
        self.refresh_all()

    def _build_ui(self):
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)
        self._add_tab(notebook, "Customers", "customers", (
            ("id", "ID", 55), ("name", "Customer", 220), ("email", "Email", 220),
            ("phone", "Phone", 140), ("address", "Address", 250),
        ), [("Add customer", self._add_customer)])
        self._add_tab(notebook, "Products", "products", (
            ("id", "ID", 55), ("sku", "SKU", 110), ("name", "Product", 240),
            ("category", "Category", 150), ("price", "Unit price", 120),
        ), [("Add product", self._add_product)])
        self._add_tab(notebook, "Sales orders", "sales_orders", (
            ("id", "Order #", 80), ("date", "Date", 110), ("customer", "Customer", 220),
            ("status", "Status", 120), ("total", "Total", 120),
        ), [("New sales order", self._add_sales_order),
            ("View details", lambda: self._view_document("sales_orders")),
            ("Create invoice", self._invoice_from_order),
            ("Update status", lambda: self._update_status("sales_orders"))])
        self._add_tab(notebook, "Purchase orders", "purchase_orders", (
            ("id", "PO #", 80), ("date", "Date", 110), ("supplier", "Supplier", 240),
            ("status", "Status", 120), ("total", "Total", 120),
        ), [("New purchase order", self._add_purchase_order),
            ("View details", lambda: self._view_document("purchase_orders")),
            ("Update status", lambda: self._update_status("purchase_orders"))])
        self._add_tab(notebook, "Invoices", "invoices", (
            ("id", "Invoice #", 85), ("date", "Invoice date", 110),
            ("due", "Due date", 110), ("customer", "Customer", 190),
            ("order", "Order #", 80), ("status", "Status", 100), ("total", "Total", 110),
        ), [("Update status", lambda: self._update_status("invoices")),
            ("View details", lambda: self._view_document("invoices")),
            ("Export printable invoice", self._export_invoice)])

    def _add_tab(self, notebook, title, key, columns, actions):
        frame = ttk.Frame(notebook, padding=8)
        notebook.add(frame, text=title)
        tree = ttk.Treeview(
            frame, columns=tuple(column[0] for column in columns),
            show="headings", selectmode="browse",
        )
        for name, heading, width in columns:
            tree.heading(name, text=heading)
            tree.column(name, width=width, anchor="w")
        tree.pack(fill="both", expand=True)
        tree.bind("<Double-1>", lambda _event: self._refresh_tab(key))
        self.trees[key] = tree
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(8, 0))
        for label, callback in actions:
            ttk.Button(bar, text=label, command=callback).pack(side="left", padx=(0, 8))
        ttk.Button(bar, text="Refresh", command=lambda: self._refresh_tab(key)).pack(side="right")

    def refresh_all(self):
        for key in self.trees:
            self._refresh_tab(key)

    def _refresh_tab(self, key):
        tree = self.trees[key]
        tree.delete(*tree.get_children())
        records = {
            "customers": self.store.list_customers(),
            "products": self.store.list_products(),
            "sales_orders": self.store.list_sales_orders(),
            "purchase_orders": self.store.list_purchase_orders(),
            "invoices": self.store.list_invoices(),
        }[key]
        for record in records:
            if key == "customers":
                values = (record["id"], record["name"], record["email"], record["phone"], record["address"])
            elif key == "products":
                values = (record["id"], record["sku"], record["name"], record["category"],
                          format_money(record["unit_price_cents"]))
            elif key in ("sales_orders", "purchase_orders"):
                name_field = "customer" if key == "sales_orders" else "supplier_name"
                values = (record["id"], record["order_date"], record[name_field], record["status"],
                          format_money(record["total_cents"]))
            else:
                values = (record["id"], record["invoice_date"], record["due_date"], record["customer"],
                          record["sales_order_id"], record["status"], format_money(record["total_cents"]))
            tree.insert("", "end", iid=str(record["id"]), values=values)

    def _run_dialog(self, title, fields):
        dialog = EntryDialog(self.root, title, fields)
        return dialog.result

    def _add_customer(self):
        values = self._run_dialog("Add customer", [
            ("name", "Customer name", None, ""),
            ("email", "Email", None, ""),
            ("phone", "Phone", None, ""),
            ("address", "Address", None, ""),
        ])
        if values:
            self._run_store_action(lambda: self.store.create_customer(**values))

    def _add_product(self):
        values = self._run_dialog("Add product", [
            ("sku", "SKU", None, ""),
            ("name", "Product name", None, ""),
            ("category", "Category", ["Computers", "Stationery"], "Computers"),
            ("unit_price", "Selling price", None, "0.00"),
        ])
        if values:
            self._run_store_action(lambda: self.store.create_product(**values))

    def _add_sales_order(self):
        if not self.store.list_customers() or not self.store.list_products():
            messagebox.showinfo("Setup required", "Add at least one customer and one product first.")
            return
        dialog = LineItemDialog(self.root, "New sales order", self.store.list_products())
        if dialog.result:
            result = dialog.result
            self._run_store_action(
                lambda: self.store.create_sales_order(
                    result["customer_id"], result["date"], result["items"],
                )
            )

    def _add_purchase_order(self):
        if not self.store.list_products():
            messagebox.showinfo("Setup required", "Add at least one product first.")
            return
        dialog = LineItemDialog(
            self.root, "New purchase order", self.store.list_products(),
            purchase=True, supplier=True,
        )
        if dialog.result:
            result = dialog.result
            self._run_store_action(
                lambda: self.store.create_purchase_order(
                    result["supplier"], result["date"], result["items"],
                )
            )

    def _invoice_from_order(self):
        choices = self.store.sales_order_choices()
        if not choices:
            messagebox.showinfo("No orders available", "Create a sales order without an invoice first.")
            return
        labels = ["{} — {} — {}".format(row["id"], row["customer"], row["order_date"]) for row in choices]
        selection = self._run_dialog("Create invoice", [
            ("order", "Sales order", labels, labels[0]),
            ("invoice_date", "Invoice date (YYYY-MM-DD)", None, date.today().isoformat()),
            ("due_date", "Due date (YYYY-MM-DD)", None, (date.today() + timedelta(days=30)).isoformat()),
        ])
        if selection:
            order_id = choices[labels.index(selection["order"])]["id"]
            self._run_store_action(
                lambda: self.store.create_invoice(
                    order_id, selection["invoice_date"], selection["due_date"],
                )
            )

    def _update_status(self, table):
        tree = self.trees[table]
        selected = tree.selection()
        if not selected:
            messagebox.showinfo("Select a document", "Select a document first.")
            return
        record_id = int(selected[0])
        values = STATUSES[table]
        selection = self._run_dialog("Update status", [
            ("status", "Status", list(values), values[0]),
        ])
        if selection:
            self._run_store_action(lambda: self.store.update_status(table, record_id, selection["status"]))

    def _view_document(self, table):
        tree = self.trees[table]
        selected = tree.selection()
        if not selected:
            messagebox.showinfo("Select a document", "Select a document first.")
            return
        record_id = int(selected[0])
        items = self.store.document_items(table, record_id)
        row_values = tree.item(selected[0], "values")
        if table == "sales_orders":
            caption = "Sales order #{} | Date: {} | Customer: {} | Status: {}".format(
                record_id, row_values[1], row_values[2], row_values[3],
            )
            amount_label = "Unit price"
        elif table == "purchase_orders":
            caption = "Purchase order #{} | Date: {} | Supplier: {} | Status: {}".format(
                record_id, row_values[1], row_values[2], row_values[3],
            )
            amount_label = "Unit cost"
        else:
            caption = "Invoice #{} | Date: {} | Due: {} | Customer: {}".format(
                record_id, row_values[1], row_values[2], row_values[3],
            )
            amount_label = "Unit price"
        window = tk.Toplevel(self.root)
        window.title(caption + " details")
        window.geometry("620x300")
        ttk.Label(window, text=caption, font=("", 14, "bold")).pack(anchor="w", padx=12, pady=12)
        details = ttk.Treeview(
            window, columns=("sku", "product", "quantity", "amount", "line_total"),
            show="headings", height=8,
        )
        for key, heading, width in (
            ("sku", "SKU", 90), ("product", "Product", 210),
            ("quantity", "Quantity", 80), ("amount", amount_label, 100),
            ("line_total", "Line total", 110),
        ):
            details.heading(key, text=heading)
            details.column(key, width=width, anchor="w")
        details.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        total_cents = 0
        for item in items:
            line_total = item["quantity"] * item["amount_cents"]
            total_cents += line_total
            details.insert(
                "", "end",
                values=(item["sku"], item["product_name"], item["quantity"],
                        format_money(item["amount_cents"]), format_money(line_total)),
            )
        ttk.Label(window, text="Total: {}".format(format_money(total_cents))).pack(
            anchor="e", padx=12, pady=(0, 12)
        )

    def _export_invoice(self):
        selected = self.trees["invoices"].selection()
        if not selected:
            messagebox.showinfo("Select an invoice", "Select an invoice first.")
            return
        invoice_id = int(selected[0])
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Export invoice",
            initialfile="invoice-{}.html".format(invoice_id),
            defaultextension=".html", filetypes=[("HTML file", "*.html")],
        )
        if path:
            self._run_store_action(lambda: self.store.export_invoice_html(invoice_id, path))

    def _run_store_action(self, action):
        try:
            action()
        except (ValueError, sqlite3.IntegrityError) as error:
            messagebox.showerror("Could not save record", str(error), parent=self.root)
        else:
            self.refresh_all()

    def _close(self):
        self.store.close()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = OrderManagerApp(root)
    root.mainloop()
