## Toon warns when part of your site does not load

When your site is not public and "Shield from other sites" is on, the browser refuses module scripts and the site's own fonts. A site built with Vite or Astro can stay blank because of that. Toon now recognises this and says so on Overview, on Access and in `toon publish`. An administrator of the site can then turn the shielding off, if the content can be trusted, or make the site public, if everyone may see it.
