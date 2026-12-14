import { defineCollection } from 'astro:content';
import { docsLoader } from '@astrojs/starlight/loaders';
import { docsSchema } from '@astrojs/starlight/schema';
import { z } from 'astro/zod';

export const collections = {
  docs: defineCollection({
    loader: docsLoader(),
    schema: docsSchema({
      extend: z.object({
        // Version de l'application où l'écran est apparu, et dernière version qui l'a modifié.
        since: z.string().optional(),
        updatedIn: z.string().optional(),
      }),
    }),
  }),
};
