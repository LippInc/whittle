-- inventory schema and seed data
CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  name TEXT
);
CREATE TABLE orders (
  id INTEGER PRIMARY KEY,
  user_email TEXT NOT NULL,
  qty INTEGER NOT NULL CHECK (qty > 0)
);
INSERT INTO users (email, name) VALUES ('ana@example.com', 'Ana');
INSERT INTO users (email, name) VALUES ('ben@example.com', 'Ben');
INSERT INTO users (email, name) VALUES ('cy@example.com', 'Cy');
INSERT INTO orders (user_email, qty) VALUES ('ana@example.com', 3);
INSERT INTO users (email, name) VALUES ('ana@example.com', 'Ana Again');
INSERT INTO orders (user_email, qty) VALUES ('ben@example.com', 0);
INSERT INTO users (email, name) VALUES ('dee@example.com', 'Dee');
