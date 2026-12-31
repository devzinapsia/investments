-- a copy of a database does not query BYMA: its authorization is of the client
UPDATE res_company SET investment_stock_source = NULL;
