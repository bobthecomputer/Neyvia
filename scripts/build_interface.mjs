// The Apply update worker builds only its chosen release folder.
import { build } from 'rolldown-vite';
import { resolve } from 'node:path';
if (!process.argv[2]) throw new Error('Choose an interface output folder.');
await build({ configFile: resolve('vite.config.mjs'), build: { outDir: resolve(process.argv[2]) } });
