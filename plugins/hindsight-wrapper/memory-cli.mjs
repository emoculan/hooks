import { readFileSync } from "node:fs";
import { callMemory } from "./memory-client.mjs";

try {
  const operation = process.argv[2];
  if (process.argv.length !== 3 || !["retain", "recall"].includes(operation)) {
    throw new Error("Usage: node memory-cli.mjs retain|recall < request.json");
  }
  const args = JSON.parse(readFileSync(0, "utf8"));
  console.log(JSON.stringify(await callMemory(operation, args), null, 2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
