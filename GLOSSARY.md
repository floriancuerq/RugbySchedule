# Glossary

**Favorite club**: the single club the user follows. It drives the My Team view, the highlighted fixtures in league views, the tab-bar badge and the iOS Home Screen icon. It is persisted in `localStorage["rs.fav"]` and mirrored in the `?team=` start-URL parameter. Owned by the Favorite club module (`createFavorite` in `index.html`). _Avoid_: favorite team, my team (the latter names the view, not the club).
