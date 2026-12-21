if (type != "object") or ((.invoices | type) != "array") or ((.invoices | length) == 0) then
  error("manifest requires non-empty invoices array")
else
  [ .invoices[]
    | select(.active == true)
    | {
        code: .code,
        unit_price: (.subtotal / .units)
      }
  ]
end
